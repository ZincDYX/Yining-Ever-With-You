"""An independent, bounded reading of the player's words before the actor proposes an answer."""
import re
from typing import Annotated, Literal

from pydantic import Field, PrivateAttr, ValidationInfo, field_validator, model_validator

from . import answer_parts
from .contracts import Data
from .event_scope import EVENT_INSTRUCTION, EventDomain, EventWindow
from .memory.anchors import folded, locate
from .memory.continuations import CONTINUATION_PROMPT, Continuations, ReportEvidence, original_pair
from .memory.facts import family_role, owner_key, property_of, recall_owner
from .memory.subjects import OWNER_SCOPE
from .memory.proofs import source_units
from .review_contracts import QuestionTarget


PROMPT = OWNER_SCOPE + """
你正在讀玩家對沈以寧說的一句話，這是一對一的對話，第二人稱通常指沈以寧本人，引述時才按引述裡的角色判斷。只判斷 player，不猜答案。只輸出下列 JSON。
topic 如有只用於理解追問在談哪個話題。延續當下關係或感受的追問屬 other，不是個人傳記。topic 絕不可用於填入引文、歸屬、授權、問題的前提或新事實，全部只從 player 取。
{"owner":"unclear","owner_words":"","subjects":[],"presentation":"unspecified","veto_words":"","disclosures":[],"question":"other","premise":"","questions":[],"event_domain":"any","event_window":"any"}
question 與 owner 分開。若問以寧自己的過去、個人習慣或人物經歷（含問題中預設的經歷）填 biography；問眼前物件的來歷或準備經過填 prop。玩家自身、兩人互動、現在感受、想像及其他都填 other。
premise 僅用於 biography。若問法預先假設了以寧的某件往事，填這段前提的連續原文，否則留空。
owner 只判斷被詢問或用來挑選物品的資料歸屬。owner_words 抄出所有者的最短原文，不是聽者或代為操作的人。
當玩家詢問自己物件上的屬性時，另填 items 字串陣列，逐項摘出被問的無生命物件名詞原文，不含所有者與屬性。不要填人、代詞、稱謂、他人的物件或僅用於選物的候選物。其餘省略。
player = 說話的玩家本人，第一人稱所有物、第一人稱的偏好或經歷。character = 正在被問的沈以寧本人，包括她過去做過什麼，即使有不合理前提也不准代她否認。
third_party = 必須有獨立的第三個人作為所有者，明確寫出此人的名字、稱謂或第三人稱代詞。mixed = 同時詢問多名所有者。其餘 unclear。只問此刻的心情用 unclear。不要把 question 的 other 填進 owner。
若同時問多人的記憶，即使共用一個問句或同一屬性，也填 owner=mixed，owner_words 抄第一人的稱呼。subjects 字串陣列逐人從 memory 提問摘出被問者的完整原文稱呼，玩家本人填「我」，親屬稱呼保留所有格。所有格中的「我」不另算一人。旁人、轉述者、聽者不列入。其餘填 subjects=[]。
presentation 單獨判斷玩家是否授權當場操作。request_display 僅表示現在要操作眼前的物品，包含問句形式的操作請求、指出實物或挑選後展示。討論未來活動不授權現在操作。
單純邀請一起查看某件物品時，聽者不是資料所有者，owner 填 unclear，question 填 other。若另外詢問來歷或經歷，一定要在 questions 逐項列出口頭問題。
explicit_veto 僅限明說不要動手、撤回、否定或只要口頭回答，必須在 veto_words 抄出拒絕或限制的原文。它優先於前文。其餘一律 unspecified 且 veto_words 留空。
disclosures 列出直接陳述可持續保存的具體資料的分句編號，包括多人各自的生活經歷、已發生的進展、作品、習慣、物品或屬性與更正。雙方的關係事件另有紀錄，不把同一事件再拆成普通個人資料。
只列實際含有屬性值或具體經歷的分句，不列鋪墊、條件、原因或補述。用 source_units 中的 u 編號字串，不輸出物件。假設、提問、命令、感受、關係事件、致歉都填 []。沒有要問的事必須填 questions=[]，不用 null。
""" + CONTINUATION_PROMPT + answer_parts.EXTRACT + EVENT_INSTRUCTION + """
先以 player 自己的視角確認所有者。第一人稱是玩家，topic 裡的以寧說話不改變本輪人稱。比較同一人的新舊資料屬 memory。
格式檢查：頂層 question 僅 other、prop、biography。questions 各項第一欄僅 memory、feeling、setting、other。
disclosures 是 source_units 的字串鍵陣列，沒有陳述就填 []。不要把 questions 的二元組放在 disclosures 裡。
"""


QUESTION_ONLY = """
請獨立辨認本輪 player 的口頭問題。只輸出 JSON，必填 questions。每一項都要有原文依據。
額外的 question 僅在問以寧的身分或個人經歷時填 biography，問物件來歷填 prop。其餘省略。沒有要拆的問題時 questions=[]。
""" + answer_parts.EXTRACT + EVENT_INSTRUCTION


def recall_subject(row):
    """Use the same ownership as the memory directory for typed preferences.

    Unbound legacy notes, observations and relationship events have no
    attribute owner. Never infer one from the text or the speaker alone.
    """
    if row.binding:
        return row.binding.subject
    entry = getattr(row, "entry", None)
    if entry and row.kind == "preference" and entry.subject_id == "player":
        return property_of(row)["subject"]
    return ""


# A one-character title needs evidence of a complete noun phrase. Use the
# original utterance: the model may have truncated both the title and question.
# Accept separators, particles, coordination and independent predicate starts.
_ROLE_END = re.compile(
    r"$|[^\w]|[的呢吗呀啊和跟与也都各还又最会常是有在想爱把要]|以及|还有|分别|两[个人]|"
    r"现在|以前|之前|后来|最近|平时|当时|今天|昨天|上次|喜欢|偏[爱好]|习惯|"
    r"[选挑喝吃买看读练学做去拿说换改叫住听穿用]|[怎什哪几谁多]"
)


def _complete_title(name, text):
    """Never match an abbreviated family role inside a longer word or name."""
    matches = list(re.finditer(r"我(?:的)?" + re.escape(name), folded(text)))
    return bool(matches) and all(_ROLE_END.match(m.string, m.end()) for m in matches)


def _memory_subjects(subjects, text, questions):
    """Each requested owner needs a separate mention in a memory question."""
    questions = folded(questions)
    remaining = folded(text)
    owners = set()
    for span in sorted((s.strip() for s in subjects), key=lambda s: (s != "我", len(s)), reverse=True):
        literal = locate(span, text)
        name = owner_key(literal)
        key = family_role(name) or name
        # A single character may be part of a name or a longer title. Only
        # allow an abbreviated family role with the player's possessive.
        if len(name) == 1 and name != "我" and not (
                family_role(name) and _complete_title(name, text)
                and any(prefix + name in remaining and prefix + name in questions for prefix in ("我", "我的"))):
            return set()
        if (not literal or folded(literal) not in questions or name not in remaining
                or not name or key in owners):
            return set()
        # Consume possessives too. Splitting one person's title across
        # overlapping question spans cannot establish a second owner.
        for prefix in ("我的", "我", ""):
            remaining = remaining.replace(prefix + name, "\0")
            questions = questions.replace(prefix + name, "\0")
        owners.add(key)
    return owners


def _shared_question(fields, text):
    """Separate clause addresses from the people each answer must cover.

    A repeated clause is not proof of multiple owners. The independent
    subject list must account for every occurrence in that same unit.
    """
    parts, names = fields.get("questions"), fields.get("subjects")
    if (not text or fields.get("owner") != "mixed" or fields.get("presentation") != "unspecified"
            or fields.get("question", "other") != "other" or fields.get("premise")
            or not isinstance(names, list) or not all(isinstance(n, str) and 0 < len(n) <= 40 for n in names)
            or not isinstance(parts, list) or not 2 <= len(names) <= len(parts) <= 6):
        return
    units = source_units(text)
    by_unit = {}
    for i, part in enumerate(parts):
        if not isinstance(part, (tuple, list)) or len(part) != 2 or not isinstance(part[0], str):
            return
        span = f"u{part[1]}" if type(part[1]) is int else part[1]
        if not isinstance(span, str):
            return
        unit = units.get(span)
        if not unit:
            literals = source_units(locate(span.strip(), text))
            unit = literals.get("u0") if len(literals) == 1 else None
        if unit and tuple(units.values()).count(unit) == 1:
            by_unit.setdefault(unit, []).append(i)
    shared = [(unit, rows) for unit, rows in by_unit.items() if len(rows) > 1]
    if len(shared) != 1:
        return
    unit, rows = shared[0]
    kinds = {parts[i][0] for i in rows}
    # "other" conveys no positive domain. Never relabel an explicit
    # feeling, history or setting, or remove a separate question.
    if (len(rows) != len(names) or "memory" not in kinds or not kinds <= {"memory", "other"}
            or len(_memory_subjects(names, unit, unit)) != len(names)):
        return
    normalized = list(parts)
    for i, name in zip(rows, names):
        normalized[i] = ("memory", locate(name.strip(), unit))
    fields["questions"] = normalized


class QuestionScope(Data):
    question: Literal["other", "biography", "prop"] = "other"
    questions: list[answer_parts.Part] = Field(max_length=6)
    event_domain: EventDomain = "any"
    event_window: EventWindow = "any"

    @model_validator(mode="before")
    @classmethod
    def conversational_scope(cls, data, info: ValidationInfo):
        # A voice-only retry must never grant a capability. When all original
        # units have their own conversational label, a redundant fine-grained
        # top-level label adds no scope. Preserve all citation checks below.
        if (cls is not QuestionScope or not isinstance(data, dict)
                or data.get("question") not in ("memory", "feeling")
                or not info.context or not info.context.get("player")):
            return data
        parts = data.get("questions")
        if not isinstance(parts, list) or not parts or not all(
                isinstance(p, (tuple, list)) and len(p) == 2 and p[0] in ("memory", "feeling")
                and isinstance(p[1], str) for p in parts):
            return data
        units = source_units(info.context["player"])
        if {p[1] for p in parts} != set(units) or data["question"] not in {p[0] for p in parts}:
            return data
        return dict(data, question="other")

    @field_validator("questions", mode="before")
    @classmethod
    def normalize_question_domain(cls, parts):
        # The broader question field uses two subtypes of authored material.
        # Neither alias grants a fact, a gesture or a citation.
        if not isinstance(parts, list):
            return parts
        def normalize(part):
            if not isinstance(part, (list, tuple)) or len(part) != 2:
                return part
            kind, span = part
            if kind in ("biography", "prop"):
                kind = "setting"
            # Only exact zero-based unit IDs are meaningful. Validate
            # against the current input in check_questions below.
            return [kind, f"u{span}" if type(span) is int else span]
        return [normalize(part) for part in parts]

    @field_validator("questions")
    @classmethod
    def check_questions(cls, parts, info: ValidationInfo):
        # The audit retry happens before any answer is approved. A partial
        # extraction cannot silently turn a compound request into a single one.
        if parts and info.context and "player" in info.context:
            player = info.context["player"]
            units = source_units(player)
            parts = [(kind, units.get(span, span)) for kind, span in parts]
            if len(answer_parts.grounded(parts, player)) != len(parts):
                raise ValueError("questions must be distinct spans of the original input")
        return parts


class SourceScope(QuestionScope):
    _report: ReportEvidence | None = PrivateAttr(default=None)
    _pending_report: ReportEvidence | None = PrivateAttr(default=None)
    continuations: Continuations = ()
    owner: Literal["player", "character", "other", "mixed", "unclear"]
    premise: str = Field(default="", max_length=600)
    owner_words: str = Field(default="", max_length=64)
    subjects: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=6)
    items: list[str] = Field(default_factory=list, max_length=6)
    targets: list[QuestionTarget] = Field(default_factory=list, max_length=6)
    presentation: Literal["show", "voice", "unspecified"]
    disclosures: list[str] = Field(default_factory=list, max_length=8)
    questions: list[answer_parts.Part] = Field(default_factory=list, max_length=6)

    @classmethod
    def voice_only(cls, reading):
        return cls(owner="unclear", presentation="voice",
                   question=reading.question, questions=reading.questions,
                   event_domain=reading.event_domain, event_window=reading.event_window)

    @field_validator("disclosures", mode="before")
    @classmethod
    def disclosure_units(cls, values):
        # The only consequence of a disclosure is a coverage check. Accept
        # wrapped IDs, but no inferred offsets or model-provided text.
        if not isinstance(values, list):
            return values
        def unit(item):
            if isinstance(item, dict) and len(item) == 1 and set(item) <= {"id", "unit", "source_unit"}:
                item = next(iter(item.values()))
            # Like QuestionScope, accept a zero-based index, never a boolean.
            # grounded() still intersects these IDs with the actual source.
            return f"u{item}" if type(item) is int and item >= 0 else item
        return [unit(item) for item in values]

    @model_validator(mode="before")
    @classmethod
    def resolve_authorities(cls, data, info: ValidationInfo):
        """Use distinct wire labels for ownership, topic and permission.

        Ask for a fresh read on contradiction. Never convert a veto into
        permission or a disputed owner's facts into the player's own.
        """
        if not isinstance(data, dict):
            return data
        fields = dict(data)
        # An empty list conveys no proposed link. Preserve malformed and
        # conflicting votes so neither can count as a missing optional vote.
        if fields.get("continuations") == []:
            fields.pop("continuations")
        text = (info.context or {}).get("player", "")
        _shared_question(fields, text)
        veto = fields.pop("veto_words", "")
        if fields.get("owner") == "third_party" or (text and fields.get("owner") == "other"):
            words = fields.get("owner_words")
            if (not isinstance(words, str) or not locate(words, text)
                    or words.strip().removesuffix("的") in {"我", "你", "妳"}):
                raise ValueError("third_party requires a distinct owner in the source")
            fields["owner"] = "other"
        if fields.get("presentation") == "explicit_veto":
            if not isinstance(veto, str) or not locate(veto, text):
                raise ValueError("a veto requires its exact source phrase")
            fields["presentation"] = "voice"
        elif veto:
            raise ValueError("conflicting presentation evidence")
        elif fields.get("presentation") == "request_display":
            fields["presentation"] = "show"
        return fields

    def grounded(self, text):
        units = source_units(text)
        owner = self.owner if locate(self.owner_words, text) else "unclear"
        # A person invited to act need not be the subject of a biographical
        # question. Keep the independent topic and the possible owner conflict
        # for the command review. Never drop an actual question or premise.
        display_only = self.presentation == "show" and not self.questions and not self.premise
        question = self.question
        # Only infer an omitted domain. Explicitly asking how she feels
        # does not describe an event in her biography. An asserted premise
        # or a separate setting question still requires a source.
        history = ("question" not in self.model_fields_set or self.premise
                   or any(kind == "setting" for kind, _ in self.questions))
        if owner == "character" and question == "other" and history and not display_only:
            question = "biography"
        premise = locate(self.premise, text) if question == "biography" else ""
        questions = answer_parts.grounded(self.questions, text)
        # A topic label sometimes names the person being spoken to. Prefer
        # the individually anchored obligations when *all* are conversational
        # and no premise is asserted. A cited life claim still triggers its own
        # independent check, regardless of this question-routing hint.
        if (question == "biography" and not self.premise and questions
                and len(questions) == len(self.questions)
                and all(kind in ("memory", "feeling") for kind, _ in questions)):
            question = "other"
        items = [name for item in self.items if (name := locate(item.strip(), text)) and 2 <= len(name) <= 40]
        disclosed = [units[k] for k in dict.fromkeys(self.disclosures) if k in units]
        pair = original_pair(units, self.continuations, text)
        # A second unit can complete a disclosure. An independent audit must
        # confirm the same link before the record may contain either detail.
        # Check the original scope too. Normalization may discard an
        # unsupported mixed-owner span, but it cannot turn it into agreement.
        single_owner = (self.owner in ("player", "unclear") and self.question == "other"
                        and not self.questions and not self.premise)
        linked = pair and single_owner and self.disclosures == [self.continuations[0][0]]
        # The reader may enumerate both spans of an event. Keep the two
        # disclosures distinct until the individual candidate votes agree.
        both = (pair and single_owner and self.owner == "player"
                and tuple(self.disclosures) == self.continuations[0][:2])
        separate = (single_owner and "continuations" not in self.model_fields_set
                    and len(disclosed) == len(self.disclosures) == 2)
        links = self.continuations if linked or both else ()
        result = self.model_copy(update=dict(owner=owner, question=question, premise=premise, items=items,
                                             questions=questions, disclosures=[pair] if linked else disclosed,
                                             continuations=links))
        result._report = ReportEvidence(tuple(result.disclosures), links) if links or separate else None
        # An unresolved owner can request a blind binding review only.
        # Preserve the original scope so normalization cannot hide dissent.
        pending = (pair and single_owner and self.presentation == "unspecified"
                   and self.owner_words in ("", "我") and set(self.subjects) <= {"我"}
                   and tuple(self.disclosures) == self.continuations[0][:2])
        result._pending_report = ReportEvidence(tuple(disclosed), self.continuations) if pending else None
        if (not pair and not self.continuations and single_owner and self.owner == "unclear"
                and self.presentation == "unspecified" and self.owner_words in ("", "我")
                and set(self.subjects) <= {"我"} and len(disclosed) == len(self.disclosures) == 2):
            # Two identified disclosures do not by themselves prove shared
            # ownership. Offer their precise boundaries for independent checks.
            left, right = self.disclosures
            candidate = ((left, right, "我"),)
            if original_pair(units, candidate, text):
                result._pending_report = ReportEvidence(tuple(disclosed), candidate, proposed=True)
        return result

    def missing(self, facts):
        # Raw observations can only request an independent fact-only read.
        # They have no authority to create a fact or grant a gesture.
        return any(not any(locate(f.value, part) for f in facts) for part in self.disclosures)

    def memory_subjects(self, text):
        questions = "\0".join(locate(q, text) for kind, q in self.questions if kind == "memory")
        return _memory_subjects(self.subjects, text, questions)

    def excludes(self, row, text=""):
        subject = recall_subject(row)
        if not subject or self.owner not in ("player", "other"):
            return False
        if self.owner == "other":
            name = owner_key(self.owner_words)
            if role := family_role(name):
                return recall_owner(subject) != role or len(name) == 1 and not _complete_title(name, text)
            # A fully specified, longer title cannot grant a shorter family row.
            stored = family_role(owner_key(subject))
            if stored and name.startswith(stored[0]):
                return True
        return (self.owner == "player") != (subject == "我")
