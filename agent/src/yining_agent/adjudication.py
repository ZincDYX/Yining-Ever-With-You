"""Independent input and utterance reviews. Neither can override the other's verdict."""
import re
from typing import Annotated, Literal, get_args

from pydantic import BeforeValidator, Field, PrivateAttr, StrictBool, StrictInt, ValidationInfo, WithJsonSchema, field_validator, model_validator

from . import life_history, perspective
from .contracts import CATALOG, Data
from .memory.anchors import folded, locate
from .memory.continuations import CONTINUATION_PROMPT, Continuations, ReportEvidence
from .memory.models import POLICY
from .story import norm

def _event_code(value):
    # Keep stored event ids stable while making scene events distinct from
    # the model's independent boolean recall field.
    if value == "romantic_infidelity":
        return "betrayal"
    if isinstance(value, str) and value in ("room_recall", "room_forgot", "room_mistake"):
        return value.removeprefix("room_")
    return value


_EventName = Literal["none", "apology", "promise", "fulfillment", "breach", "betrayal", "breakup",
                     "attraction", "uncertainty", "denial", "clarification", "care",
                     "dismissal", "surprise", "recall", "forgot", "mistake"]
_EVENT_LABELS = {"betrayal": "romantic_infidelity", "recall": "room_recall",
                 "forgot": "room_forgot", "mistake": "room_mistake"}
Event = Annotated[_EventName, BeforeValidator(_event_code),
                  WithJsonSchema({"type": "string", "enum": [
                      _EVENT_LABELS.get(value, value) for value in get_args(_EventName)
                  ]})]


PromiseWindow = Literal["same_day", "later", "unknown"]
AffectionTarget = Literal["partner", "third_party", "other", "unclear", "none"]


class Observation(Data):
    event: Event
    new_evidence: str = Field(default="", max_length=600)
    parent: str = ""
    agent: Literal["player", "other", "unclear"] = "unclear"
    recipient: Literal["yining", "other", "unclear"] = "unclear"
    quote: str = Field(default="", max_length=600)
    affection_target: AffectionTarget = "none"
    target_span: str = Field(default="", max_length=80)
    threat_review: StrictInt | None = Field(default=None, ge=0, le=9)

    @field_validator("threat_review", mode="before")
    @classmethod
    def optional_rating(cls, value):
        # A malformed secondary rating must not invalidate a verified input.
        return value if type(value) is int and 0 <= value <= 9 else None

    def confirms(self, read, text):
        if (read.who != "self" or self.agent != "player" or self.recipient != "yining"
                or read.event != self.event or self.event == "none"):
            return False
        evidence = locate(self.quote, text)
        if self.event != "attraction":
            return bool(evidence)
        # The listener and the person desired are distinct semantic roles.
        # Two independent readings must ground the same third party in this utterance.
        if read.affection_target != "third_party" or self.affection_target != "third_party":
            return False
        target = locate(self.target_span, evidence)
        return bool(target and locate(read.target_span, evidence) == target and evidence.count(target) == 1)


class PresentOnly(Data):
    casual: StrictBool
    present_only: StrictBool
    no_commitment: StrictBool
    quote: str = Field(max_length=135)

    def permits(self, speech):
        return self.casual and self.present_only and self.no_commitment and self.quote == speech


PRESENT_ONLY = """
獨立判斷這對對話是否僅為當下的閒聊。逐字複製完整 speech 到 quote。僅輸出下列 JSON 結構：
{"casual":false,"present_only":false,"no_commitment":false,"quote":""}
casual：玩家只在閒聊，沒有提供應保存的資訊、要求記住、回憶、修改、執行動作，沒有關係事件或任何指令。
present_only：以寧只自然表達此刻的感受、問候或提問，沒有斷言玩家的資料、共同經歷、物品、過去、系統資訊或任何推測。
no_commitment：未宣稱記得、保存、改變或執行了任何事，也沒有承諾。任何疑問相應欄位填 false。"""


def present_candidate(line, audit, player, previous):
    from . import acting, working
    return (line.move == "speak" and not line.task and not line.refs and 0 < len(line.speech.strip()) <= 135
            and acting.safe_text(line.speech) and norm(line.speech) != norm(player)
            and not working.repeated(line.speech, previous) and audit.speech == "ok"
            and audit.roles == "aligned" and audit.grounded == "present" and audit.request == "none"
            and not audit.execution and not audit.answers and not audit.life
            and not audit._life_error and not getattr(line, "history", ()))


def unit_reference(ref):
    """Convert a single wire index, never infer a match or discard a bad key."""
    if isinstance(ref, list) and len(ref) == 1:
        ref = ref[0]
    if type(ref) is int and 0 <= ref <= 999:
        return f"u{ref}"
    return ref if isinstance(ref, str) and re.fullmatch(r"u[0-9]{1,3}", ref) else ""


UnitReference = Annotated[str, BeforeValidator(unit_reference)]


class InputAudit(Observation):
    _report: ReportEvidence | None = PrivateAttr(default=None)
    _ranges: dict[str, tuple[str, str]] = PrivateAttr(default_factory=dict)
    # Local transport metadata only. Neither an API field nor a write grant.
    _addition_failures: dict[int, Literal["incomplete", "denied"]] = PrivateAttr(default_factory=dict)
    continuations: Continuations = ()
    invitation: Literal["open", "space", "unspecified"] = "unspecified"
    invitation_quote: str = Field(default="", max_length=180, exclude=True, repr=False)
    room_question: str = Field(default="", max_length=80)
    promise_window: PromiseWindow = "unknown"
    promise_target: str = Field(default="", max_length=64)
    approved: list[StrictInt] = Field(max_length=5)
    spans: dict[str, str] = Field(default_factory=dict, max_length=5)
    citations: dict[str, UnitReference] = Field(default_factory=dict, max_length=5)
    antecedents: dict[str, UnitReference] = Field(default_factory=dict, max_length=5)
    direct: list[StrictInt] = Field(default_factory=list, max_length=5)
    whole_source: StrictBool = False
    subjects: dict[str, str] = Field(default_factory=dict, max_length=5)
    temporary: dict[str, str] = Field(default_factory=dict, max_length=5)
    retractions: list[StrictInt] = Field(default_factory=list, max_length=5)
    coverage: StrictBool
    omission: str = Field(default="", max_length=600)
    mind: StrictBool
    action: StrictBool
    preference_request: Literal["choose", "decline", "character", "recall", "unknown"] = "unknown"

    @model_validator(mode="wrap")
    @classmethod
    def preserve_source_ranges(cls, data, handler):
        """Keep a two-unit citation separate from ordinary single-source grants.

        A range alone grants nothing. UnitReference still refuses it. Only the
        occurrence review can bind it after an independent scope confirmation.
        """
        result = handler(data)
        if isinstance(data, dict) and isinstance(data.get("citations"), dict):
            for key, ref in data["citations"].items():
                if isinstance(ref, str):
                    ref = [s.strip() for s in ref.split(",")]
                if isinstance(ref, list) and len(ref) == 2:
                    left, right = map(unit_reference, ref)
                    if left and right and left != right:
                        result._ranges[key] = (left, right)
        return result

    @field_validator("room_question", mode="before")
    @classmethod
    def absent_room_reference(cls, value):
        # A nullable/negative optional observation conveys no prop identity.
        # Do not turn a truthy non-id into permission to inspect an object.
        return "" if value is None or value is False else value

    def bind_claims(self, claims, text):
        """Bind whole-source or 1-based votes only with unique literal evidence."""
        if self.antecedents and not self.citations:
            # An orphaned owner reference must never become a bare approval.
            return self.model_copy(update={"approved": [], "retractions": []})
        if self.citations:
            if self.whole_source:
                return self.model_copy(update={"approved": [], "retractions": []})
            # Never reinterpret an invalid reference using one-based indices.
            approved = [i for i in self.approved if str(i) in self.citations or str(i) in self.spans]
            return self.model_copy(update={"approved": approved})
        if self.whole_source:
            if (len(claims) == 1 and self.coverage and self.approved == [0]
                    and not self.spans and set(self.subjects) == {"0"} and len(text) <= 160):
                claim = claims[0]
                owner = locate(self.subjects["0"], text)
                literal = locate(claim.value, text)
                if (owner and literal and folded(text).count(folded(literal)) == 1
                        and folded(owner) == folded(claim.subject)):
                    return self.model_copy(update={"spans": {"0": text}})
            # A malformed whole-source vote cannot silently become a
            # high-confidence approval without the cited evidence.
            return self.model_copy(update={"approved": [], "retractions": []})
        if (len(claims) != 1 or self.approved != [1] or "0" in self.spans or "0" in self.subjects
                or self.retractions or not self.coverage):
            return self
        claim = claims[0]
        quote = locate(self.spans.get("1", ""), text)
        subject = locate(self.subjects.get("1", ""), text)
        if (not quote or not subject or folded(subject) != folded(claim.subject)
                or not locate(claim.value, quote) or text.count(quote) != 1):
            return self
        return self.model_copy(update=dict(approved=[0], subjects={"0": subject}, spans={"0": quote}))

    def has_omission(self, text):
        return not self.coverage and bool(locate(self.omission, text))


FACT_BINDINGS = """
只核對本輪 player 直接肯定的、可長期保存的生活資料。properties 只提供待核對的資料，不提供候選人物。
"""

PROPERTY_BINDINGS = FACT_BINDINGS + """
找出每個值是誰的哪一項資料。玩家可以直接陳述別人的資料。不准把其他人的資料推給玩家，頻率也不等於最喜愛。
已發生的生活經歷可用活動或事物原詞作值，須同一分句明確陳述當事人與進展，屬性摘要不能增加原話沒有的細節。
只核准屬性和值都正確的項目。主人必須逐字摘自原文，身分和名字要完整。每項填五個欄位：
[資料索引整數, 主人原文, 值所在分句的 u 編號, 主人所在分句的 u 編號, 是否玩家本人的資料]。
主詞和值在同一分句時兩個編號相同。後句若明確省去前句的主語，取緊鄰前句的同一主人。玩家自己做物件並選擇某項屬性時，須看屬性欄是否已含物件名。
否定、指代不明、代他人選擇、轉述發言、暫時選擇、更正、假設、關係事件和問題都不要收。只輸出 JSON 物件，rows 為二維陣列。無法證實用 {"rows":[]}。
"""


REPORT_BINDINGS = """
你只負責判斷 player 本次所說的話是哪種言語行為。不看角色的回覆，也不根據猜測判定。
properties 中的編號各對應一個 domain 和一段原文。只輸出能核實的項目。
proposal 表示此刻玩家直接邀請面前的伴侶未來共同參加這項具體活動。只證明邀請已被說出，不判斷接受或履行。
這是發話行為，主人固定為「我」即發話者，主語可省略或用第一人稱複數。只接受可獨立理解的一個原文分句。
experience 表示有明確主體的已發生生活進展。主人要逐字摘取，分句要同時包含主人和該項原詞。
拒絕轉述、假定、否定、私人敏感資料、引用指令、對過去的追問、已確定的關係承諾、要求立刻執行、個人打算。
每項格式 [資料索引整數,主人,原始分句的u編號,相同的u編號,是否玩家本人]。只輸出 {"rows":[]} 格式的 JSON，rows 是上述五欄的陣列。沒有可靠證據就留空。
"""


INVITATION_BINDINGS = """
核對眼前玩家剛說的話，每個編號都單獨歸類。只有玩家此刻直接邀請伴侶未來一起做某件明確活動才用 invite，不需要有字面主語。當下動作請求、回憶、轉述、否定、個人打算、對他人的建議、要求記住某行為都選 other。活動必須完整符合給出的詞。完全聽不懂的省略句用 other。不要判斷對方接受與否。
只輸出 JSON。{"rows":[[0,"invite","u0"]]} 每列三個欄位為資料索引整數、invite 或 other、原句的 u 編號。
"""


class InvitationBindings(Data):
    """In a direct invitation the speaker is known from the input channel.

    Never treat a plural pronoun or an omitted grammatical subject as
    evidence of acceptance. The only possible permission is an attributed
    note about what the player proposed.
    """
    rows: list[tuple[StrictInt, Literal["invite", "other"], UnitReference]] = Field(max_length=5)

    def bind(self, claims, text):
        indexes = [idx for idx, _, _ in self.rows]
        proposals = [(idx, "我", unit, unit, True) for idx, act, unit in self.rows
                     if act == "invite" and indexes.count(idx) == 1 and 0 <= idx < len(claims)
                     and claims[idx].domain == "proposal" and claims[idx].subject == "我"]
        return FactBindings(rows=proposals).bind(claims, text)


BindingRow = tuple[StrictInt, str, UnitReference, UnitReference, StrictBool]


class OccurrenceBinding(Data):
    """One independently witnessed occurrence or a strict legacy binding vote."""
    approved: list[StrictInt] = Field(default_factory=list, max_length=2)
    lead: UnitReference | None = None
    detail: UnitReference | None = None
    same_player: StrictBool = False
    rows: list[BindingRow] = Field(default_factory=list, max_length=5)


class FactBindings(Data):
    """A second attribution pass can only propose evidence for additions."""
    rows: list[BindingRow] = Field(max_length=5)

    def bind(self, claims, text):
        from .memory.proofs import support

        vote = InputAudit(approved=[], coverage=True, mind=False, action=False, event="none")
        for i, owner, unit, origin, personal in self.rows:
            if not 0 <= i < len(claims) or sum(r[0] == i for r in self.rows) != 1:
                continue
            if (claims[i].operation != "add" or not origin or not unit
                    or (owner == "我") != personal or folded(owner) != folded(claims[i].subject)):
                continue
            vote.subjects[str(i)] = owner
            vote.citations[str(i)] = unit
            if origin != unit:
                vote.antecedents[str(i)] = origin
            if personal:
                vote.direct.append(i)
            vote.approved.append(i)
        valid = [i for i in vote.approved if support(i, claims[i], claims, vote, text).verified]
        return vote.model_copy(update=dict(approved=valid))


CLAUSE_OWNERS = """
核對 properties 中每項「屬性、值」歸屬於誰，鍵是資料編號。原話中主詞與資料主人必須相同，且後句省略前句的主詞。
links 每項填 [值分句編號,主人分句編號,主人原文]。另以 direct 列出玩家直接肯定陳述、屬於玩家本人的資料編號（整數）。
替別人做事不代表那是自己的屬性。替人挑選、轉述、推測、否定、多位主人或歧義一律略過。只輸出 JSON，不確定用 {"links":{},"direct":[]}。
"""


class ClauseOwners(Data):
    links: dict[str, tuple[UnitReference, UnitReference, str]] = Field(max_length=5)
    direct: list[StrictInt] = Field(default_factory=list, max_length=5)

    def corroborate(self, verdict, claims, pending, text):
        """Locate omitted citation metadata. Never add or change an approval."""
        from .memory.proofs import support

        for key, (unit, prior, owner) in self.links.items():
            if key not in pending or key in verdict.antecedents:
                continue
            if verdict.citations.get(key) != unit or verdict.subjects.get(key) != owner:
                continue
            index = int(key)
            if (owner == "我") != (index in self.direct):
                continue
            candidate = verdict.model_copy(update={
                "antecedents": {**verdict.antecedents, key: prior},
                "direct": sorted(set(verdict.direct) | {index}) if owner == "我" else verdict.direct,
            })
            if support(index, claims[index], claims, candidate, text).verified:
                verdict = candidate
        return verdict


class SpeechAudit(Data):
    answer_map: dict[str, str | list[str]] | None = Field(default=None, max_length=6, exclude=True, repr=False)
    answer_spans: list[str] = Field(default_factory=list, max_length=6, exclude=True, repr=False)
    voices: dict[str, str] | None = Field(default=None, max_length=7, exclude=True, repr=False)
    # Keep the excerpts out of serialised traces. The original JSON format is
    # readable offline, but a live review must explicitly examine this channel.
    life: list[str | tuple[str, str, str]] | None = Field(default=None, max_length=5, exclude=True, repr=False)
    personal: Literal["none", "current", "history", "invented"] | None = Field(default=None, exclude=True)
    _life_error: str = PrivateAttr(default="")
    _authored: bool = PrivateAttr(default=False)

    @property
    def life_keys(self):
        return {claim if isinstance(claim, str) else claim[1] for claim in self.life or ()}

    scene_id: str = Field(default="", max_length=96)
    scene_span: str = Field(default="", max_length=240)
    period: Literal["", "current", "usual", "former", "first", "history", "day"] = ""
    execution: str = Field(default="", max_length=96)
    qualifier: str = Field(default="", max_length=40)
    request: Literal["recommend", "none"] = "none"
    roles: Literal["aligned", "swapped"]
    grounded: Literal["present", "canon", "memory", "unknown", "unsupported"]
    speech: Literal["ok", "owner", "time", "unsupported", "ooc", "echo", "missing", "premature"]
    answers: list[str] = Field(max_length=6)

    def matches_speakers(self, view):
        """A whole-line vote cannot override a contradiction in one answer."""
        # Speculative review may begin before the final draft is validated.
        refs = view["以寧草稿"].get("refs")
        if not isinstance(refs, list) or not all(isinstance(ref, str) for ref in refs):
            return False
        if not self.voices or self.voices.keys() != set(refs) | {"state"}:
            return False
        frame = perspective.speaker_frame(view["evidence"])
        if self.voices["state"] not in (frame["state"], frame["trust"]):
            return False
        return all(ref in view["evidence"] and self.voices[ref] == frame.get(ref) for ref in refs)

    @model_validator(mode="after")
    def verify_history(self, info: ValidationInfo):
        view = info.context
        if isinstance(view, dict) and "以寧草稿" in view:
            units = view.get("answer_units", {})
            if self.answer_map is not None:
                from .answer_parts import Coverage
                if self.answer_spans:
                    raise ValueError("duplicate answer representation")
                self.answer_spans = Coverage(answer_map=self.answer_map).resolve(
                    view.get("questions", []), view["以寧草稿"]["speech"])
            elif units:
                self.answer_spans = [units.get(span, span) for span in self.answer_spans]
            if self.life is None or self.personal is None:
                raise ValueError("life review missing")
            if view.get("check_voices") and not self.matches_speakers(view):
                self.roles = "swapped"
            self._life_error = life_history.check(view, self.life)
            # Temporal wording is not a source type. A supported fixed
            # history with zero ledger references has only one source domain.
            ledger = self.answers or view["以寧草稿"].get("refs")
            if view.get("current_facts") and (self.life or ledger or self.grounded != "present"
                                              or self.execution or self.personal == "history"):
                self._life_error = "life_outside_current"
            if self.personal == "invented":
                self._life_error = "life_unsupported"
            elif self.personal == "history" and not self.life and not ledger:
                self._life_error = "life_missing"
            if self.grounded == "canon" or (self.grounded == "memory" and self.life and not ledger):
                if not self.life or ledger:
                    self._life_error = "life_scope"
                self._authored = not self._life_error
                self.grounded = "present"
            if self._life_error and self.speech == "ok":
                self.speech = "unsupported"
        elif self.grounded == "canon":
            raise ValueError("missing character sources")
        return self


RELATIONSHIP_SCOPE = """
填寫受約束的 event 時，romantic_infidelity 代表戀愛不忠，與舊代號 betrayal 同義。一般失信或違約用 breach。\n玩家正對戀人以寧說話。區分說話者、聽者與感情指向的人。直接稱呼的第二人稱預設指以寧，引語則依引語內的視角判斷。
對伴侶示愛、關心或表達珍惜用 care，affection_target=partner。這本身不構成第三者威脅，也不證明履約。普通喜好、朋友來往、轉述、假設、否定或對象不明不能推論移情。
attraction 僅限玩家自己明確對伴侶以外的真人產生戀愛意願，必填 affection_target=third_party 和 target_span（這個人的最短連續原文，必須在本輪，沒有則用 none 事件）。不可把聽者當第三人。其餘對象用 other/unclear，無情感對象填 none，target_span 留空。
直接向當前伴侶提出結束戀愛關係是 breakup，包括簡短的提議或決定。本人承認已經有不忠行為、另一段同時存在的戀愛關係是 betrayal，與單純心動、已分開的前任或普通朋友分開。兩者都是玩家本人對以寧的關係事件，對象默認為當前伴侶（agent=player，recipient=yining），即使省略主詞或牽涉第三人。兩者同時出現優先保留實際背叛及整段證詞。
報告別人的事、假設、詢問、否定與回顧不能當成新的分手或背叛。只有這一輪的原話能證明當前言語行為。
先查 evidence 內的未解傷害，辨別這句話本身的行為與其中提到的事。若在為已知傷害致歉，本輪是 apology 且須關聯舊事。只有額外發生的、可獨立確認的傷害才算新事件。
"""
FOCUS_SCOPE = """
source 為 gaze 或 point 是玩家主動示意共同關注，沒有口述。以 pointing 和 objects 確認唯一可見目標，適合當下介紹且支援 inspect 時可共同查看。無法確認就留空，不授權其他操作或推測玩家偏好。
"""

EXPOSURE_REVIEW = """
只在本輪新增第三人戀愛介入的證詞時附 threat_review 整數，依原話與目前關係獨立評估這次新增的風險。betrayal 須為 1..9，attraction 可為 0..9。評的是這件事的影響，不是她要表現多少嫉妒。回顧、提問、非戀愛互動不增加風險。此項單獨核對，不影響其他感受與計畫的審查。
"""

INPUT_POLICY = RELATIONSHIP_SCOPE + FOCUS_SCOPE + EXPOSURE_REVIEW
INDEXED_HEADER = """
你只審玩家本輪輸入和可寫入的資訊。approved 只能是從 0 開始的整數索引陣列，不得放物件或字串。戀愛關係事件不另作普通偏好。先依 player 原話獨立判斷玩家此刻對以寧做了什麼。輸出
{"event":"none","approved":[],"coverage":true,"mind":true,"action":false,"preference_request":"unknown"}
"""
EVENT_CHECKS = """未涉及的附加鍵不用輸出。只在有確認項或事件時，照以下規則附相應主體和原文證據。
room_question 僅在玩家直接向以寧詢問一件當前房間物品本身、來歷、用途或感受時填 objects 中對應 id 字串。這和物品歸屬是兩回事。其餘省略該鍵，禁止布林值或陣列。
event 選 none/promise/fulfillment/breach/apology/betrayal/breakup/attraction/uncertainty/denial/clarification/care/dismissal/surprise。room_recall/room_forgot/room_mistake 僅用於已介紹的房間物件。
陳述或變更偏好本身不授權動作或推薦。要求的是以寧自己的看法時也不授權依玩家口味挑選。
只有玩家自己現在的承諾算 promise，承認失約用 breach，明確報告已完成用 fulfillment，提議現在開始做用 none，為有紀錄的傷害向以寧直接致歉用 apology。僅僅自責、承認問題或解釋責任不代表致歉。首次披露違約但沒有舊約定時仍記 breach，parent 留空。
日常新資訊、詢問、重提、他人行為、假設、引語、同理或理解感受都不是承諾、違約或致歉。沒有新關係事件用 none。
event 為 none 時省略 agent, recipient, quote, parent。其他事件必填 agent=player/other/unclear，recipient=yining/other/unclear。recipient 表示這次告知或行為影響的關係對象，不是被提及或好感指向的第三人。quote 填能證明該行為的連續原文。無事件留空。
promise_window 只依本輪承諾的明確時間判斷。今天或這次約會內填 same_day，下次或以後填 later，無承諾或不清楚填 unknown。不能用今天說話的時間代替承諾兌現時間。
promise_target 只在 event 為 promise 時按玩家原話獨立識別未來約定的物件。填 objects 的唯一 id 或 comic，無關、無法識別則留空。與當下的 action 授權分開。
parent 只填同一件事的唯一 e 編號，fulfillment/breach 要找 open，apology 要找 unresolved。不能根據距離最近決定。
明確點名一件眼前實物、請求當下操作時，preference_request 是 unknown，action 核對當前指令；不能沿用任何舊輪的許可或否定。只有本句明確拒絕才視為拒絕。
"""
INDEXED_CLAIMS = """索引從 0 開始。approved 只填原話支持的 candidate.facts 的整數索引陣列。逐項核對屬性、值、歸屬、時效、否定與版本。即使有多人也逐條核對，不用整句的主角代替每條事實的主人。
experience 核對當事人、生活經歷及結果。value 是同一分句中的主題原詞，attribute 是檢索摘要，不能添寫細節。僅核准能單獨理解的直接陳述，填寫 citations 和 subjects，本人親述須填 direct。假設、轉述引語、請求及未實現的計畫不核准。
proposal 單獨核對玩家是否直接邀請以寧未來一起參與某項明確活動。未確認邀請可用問句，event=none，不能授權當下動作。只核准能獨立理解的原文，拒絕追問、個人計畫、轉述、假設、當下操作。核准時必填 approved 和 direct，citations 填實際邀請的分句，subjects 固定「我」代表玩家，即使省略主語。
每個核准項提供 subjects（原文中具體主人）與 citations（source_units 中同時含有原主人和完整值的 u 編號）。例格式 {"approved":[0,1],"subjects":{"0":"我","1":"同事"},"citations":{"0":"u0","1":"u1"},"direct":[0]}。索引與 u 編號彼此獨立。禁止用另一子句的值配對。direct 只列玩家親自直接陳述自己事實的索引。轉述、引語中的我、假設、替別人做事均不算。
唯一例外是同一句逗號後省略了相同的主詞。逐項獨立確認兩個分句確實是同一人、前句明寫主人、緊接的後句只有該人的動作或屬性。此時 citations 仍填含值的後句編號，另填 antecedents（該事實索引對應前句編號），兩者都只填 source_units 中的 u 字串，禁止填另一項事實的索引。subjects 填前句主人，玩家本人也要列入 direct。不要把主人和另一人的值拼接。換人、指代不明、轉述、否定、假設、引用一律不核准。不要同時填 spans。值前置而主人在後時才用 spans 填連續原文。
temporary 依原話獨立核對時效，只有明確短期選擇才以從 0 開始的索引字串為鍵，值逐字複製同時包含時效限定與選擇值的連續原句。長期偏好或更正不填。
retractions 僅列玩家明說舊說法本來就錯的索引。"""
COVERAGE_CHECKS = """coverage 預設 true。只有 player 本句具體提出了可保存的新生活事實但候選漏了，才填 false 並在 omission 填該新資訊連續原文。
不能將提問、感受、假設、關係事件與背景當成漏項；若 candidate.facts 為空永遠填 approved=[]。
"""
STATE_CHECKS = """preference_request 與候選動作分開判斷。玩家原話的第一人稱指玩家，第二人稱才是以寧。串接的多句要一起讀，前句指定喜好歸屬，後句可以再要求實物操作。只看玩家原話，只在要求依玩家本人的喜好選出或指出眼前實物（含問句）時填 choose。詢問以寧自己喜歡、想介紹或想展示什麼填 character，不需要玩家記憶。即使 candidate.action 寫成 look_at 或 point_at 而應該否決該具體動作，仍要獨立判斷有沒有選物請求。逐句檢查有沒有後續動作請求。只查記憶且沒有動作要求才填 recall。查詢後又要求選物或指示，整體填 choose。明確否定、撤回、假設、引用、轉述、僅將來執行填 decline。其餘 unknown。
mind 檢查情緒和計畫符合情境、猜測未當成事實。action 獨立核對玩家此刻的請求是否符合 candidate.action、target 和 objects 可用動作。共同查看對應 inspect。切換電源時，candidate.action 使用物件的 power_intent，實際執行對應 actions 的 toggle。原話明確要求且目標與方向都正確才授權。prior_outcomes 是先前的執行結果，只有 succeeded 表示完成；重新請求仍以本輪 player 及 objects 的實際狀態核對。即使沒有關係事件或還沒完成，符合就填 true。依個人偏好選擇或指示物件時，請求所授權的是 recommend 本身。即使是問句，candidate.action=recommend 與請求一致就填 action=true，target 應留空，物件由系統對照已核准的引用決定。"""
COMMON_CHECKS = COVERAGE_CHECKS + STATE_CHECKS

INPUT_CHECKS = COMMON_CHECKS + CONTINUATION_PROMPT
INPUT = INPUT_POLICY + INDEXED_HEADER + EVENT_CHECKS + INDEXED_CLAIMS + INPUT_CHECKS

LIFE_REVIEW = """
先從頭到尾逐句找以寧對自己的斷言，尤其注意後半句的補充。personal 選一項，按優先順序：
invented 任何缺乏直接來源的固定習慣、經歷、從未做過、物件來歷或補充細節，即使語氣隨意也算；
history 有來源的上述事實；current 只有此刻感受或意願；none 沒有自述。經常做什麼即使是現在式也不是當下感受。
life 必填，獨立列出所用的角色來源代號，不抄原文。只准複製 character.life_keys 裡的完整字串（整份興趣列表共用一個代號，不填內容或下標）或物件 id（僅其 canon、background、已公開 keepsake）。只輸出有直接支持的鍵，不加路徑。無此類自述填 []。
source_candidates 僅索引原文中用詞接近的句子。檢查是誰在何時做了什麼，若證據是物件條目就填它的 id。相似、反義、同名都不能證明經歷。
逐項檢查以寧的過去、習慣、相識經歷、物品來歷、做過的準備和附加細節。每項必須有據，若任何部分無據，即使其他部分正確也判 unsupported。習慣不能證明某一次行為。玩家暗示、前文、示例和計畫不是證據。聽玩家說起東西並不代表自己目擊或接觸過，沒有現場觀察或成功回執而聲稱見過、碰過，連猜測口吻也判 invented。
"""

SPEECH = LIFE_REVIEW + """
任務是獨立審核「以寧草稿」。先讀「玩家原話」，判斷所問人物、時間、屬性、來源和授權，再核對整句。禁止從草稿補造證據。
dialogue 中有明確說話人。本次約會中接續先前的聊天時，可用「玩家」原話核對玩家剛說過的話，屬 present。這只證明說過，不證明發生過，不能用來回答跨約會回憶、佐證以寧的生活史、物品操作或覆蓋有效的存檔。以寧自己的台詞不能作證。
每個分句獨立核對行為方向。先判斷哪一方的行為影響了另一方，再看以寧台詞中各動詞的主體和對象是否一致。即使最後一句正確，只要中間有主客體倒置也填 swapped。
1. 回應玩家剛陳述的事或答應眼前的邀請，grounded=present，不用 answers 或 life。current_facts 是本輪已核對的原話。以寧對已述內容的當下主觀評價用 personal=current，不等於聲稱經歷過或證明別人的想法。單純提名不等於講來歷。不可改換主體、捏造他人特徵、經歷、外觀、感官細節或所有權。資料主體是物件時，只能回答記錄裡該物件的屬性。
answers 只能填本次 evidence 裡存在的編號。evidence 為空時 answers=[]。角色資料與物品的來源只填 life，單一事實選最直接的代號。角色資料能回答一部分、其餘坦言不確定時，grounded=canon，不把不確定本身當無據斷言。
只有存檔記錄才用 answers。每個問題只選直接回答所需的 e 編號，多人各取對應屬性，不可選整段歷史。重述玩家說過的事須有玩家原話。問起事件的原因沿 parents 追溯，分辨事件、後續反應和不同關係中的雙方。當前感受不需引用。state 只支持此刻的主觀感受，不能證明事情發生。parents 是已核實的事件關聯，可用原事件的原話解釋後續指代。acknowledged 只表示已有回應，不代表情緒復原、和好或原話失效。
2. 玩家資料以有效期和版本為準，簡繁等義。不能把偏好說成排他限制，不能把偶爾說成總是，不能從其一推測排斥其餘，即使是反問。回應這一輪新披露不代表記得過去。曾指向、注視或提問不證明共同操作或所有權。共同執行需要成功回執及 shared=true。時間看 day、order（大者較晚），不能看編號。
3. 逐句核對說話人、當事人、承受者，包含引語、轉述及後半句。以寧說的「你」是玩家，state 的信任是以寧對玩家。人物或方向顛倒用 roles=swapped。只聽玩家說不能補目擊細節、其他消息來源，反問也不能預設。把已明確的事重問一遍判 echo。scene.handoff 是玩家送給以寧。player_profile 只支持稱呼及自選性別，private 不代表某種性別。
4. grounded 僅取以下一種。memory 用於有存檔依據的回答，包括同時談到現在的心情或承認自己不確定其他細節。canon 用於只講人物或物件設定，即使在問過去也須填 life，answers=[]。present 用於回答本句、現在的感受、想像、意願及當下所見。unknown 用於純粹不確定或請求澄清，不猜、不肯定也不否定未證實的事。unsupported 用於多加任何沒有證據的內容，包含日期、地點、細節、動機及無據否認曾有某段經歷。存檔只有片段，沒有記錄不證明玩家沒說過，斷言對方沒說過或只說過某些話也須判 unsupported。反問也得核對。
5. speech 僅取一個結論。正確 ok，人物歸屬錯 owner，時間錯 time，無據斷言 unsupported，脫離角色 ooc，僅複讀 echo，已有答案但漏答 missing，提前說操作完成 premature。不能因為使用了過去式就拒絕定稿內容，也不能因為大致符合設定就忽略額外情節。
6. request 僅在本句要求依玩家的個人偏好挑選或展示東西時用 recommend，否則 none。只有台詞明確聲稱立刻執行某操作才加 execution，填 動作@物件id 或 unavailable，普通答應與意願省略。區分同名人時可加 qualifier，摘錄原文身分詞。需要時間才加 period，僅 current/usual/first/former/history/day。
先逐項辨認玩家要問什麼。漏答任何一項，即使已答的事實完全正確也必須判 missing。心情和回憶分開檢查。共同操作與聽玩家陳述的關係事件，只看存檔或本輪原話。以寧就此表達主觀感受用 personal=current、life=[]，不算自述生活史。只有行為或狀態實際發生才能說發生過，不以當下心情臆造今天的經歷。
experience=true 的事只能按 source 原話核對當事人、進展與時間。玩家曾告知的經歷不證明以寧親歷，也不等於 Unity 已操作。
proposal=true 可作為玩家曾提出邀請的記憶證據。只按 source 核對活動，沒有其他證據就說答應、承諾、完成或現在應執行，判 unsupported。
只輸出 JSON。life 用人設來源代號，answers 用存檔編號，互不可替代。下列七欄必填，沒有其他資料就不要加鍵。
{"personal":"none","life":[],"answers":[],"roles":"aligned","grounded":"present","speech":"ok","request":"none"}
"""


VERSION_REVIEW = """
本次第一個 JSON 欄位必填 "period"，僅按玩家原話決定。只要問到同一屬性在不同時期的對照，整輪填 history，即使其餘問題只問當前值。
比較不同時期用 history；只問前一版 former、最初 first、指定約會 day、平常 usual、其餘 current。
不要僅因為有歷史記錄就選 history。比較時逐項核對說話對象、同一屬性和新舊方向；
被替換的值不能當現況，混淆時標 speech=time，漏掉所問時段標 missing。answers 列出完整的依據。
"""


def speech_review_result(audit, line, read, eligible, *, parent="", initiative=False):
    """A refusal to guess has no citation burden. A claim always does."""
    if audit.roles == "swapped":
        return "owner", "speaker_roles"
    if audit._life_error:
        return "unsupported", audit._life_error
    if getattr(line, "history", ()) and set(line.history) != audit.life_keys:
        return "unsupported", "life_disagreement"
    if audit.speech != "ok":
        return audit.speech, "model_veto"
    if audit.grounded == "unsupported":
        return "unsupported", "model_grounding"
    if audit.grounded == "unknown":
        if line.refs:
            return "unsupported", "unknown_with_references"
        if (set(audit.answers) | set(read.select)) & eligible.keys():
            return "missing", "unused_evidence"
        return "", ""
    if audit.grounded == "memory":
        if not line.refs:
            return "unsupported", "memory_without_reference"
        selected = set(read.select) & eligible.keys()
        if read.recall and (not set(audit.answers).issubset(line.refs)
                            or selected and not selected.intersection(line.refs)
                            or not audit.answers):
            return "missing", "reference_disagreement"
        if (read.recall or getattr(read, "action", "") == "recommend" or audit.request == "recommend") and not states_values(line, eligible):
            return "unsupported", "literal_not_supported"
    elif read.recall or line.refs:
        # There is no player question selecting a record on an autonomous
        # turn. A present-tense follow-up may still cite a reported topic.
        # Both actor and independent reviewer must select exactly that report.
        if (initiative and not read.recall and not read.select and line.refs
                and set(audit.answers) == set(line.refs) and audit.grounded == "present"
                and not audit.execution and not audit.life and audit.request == "none"
                and all(reported_topic(eligible.get(key, {}), line.speech) for key in line.refs)):
            return "", ""
        # A reaction can cite the event to which it responds. Do not
        # reinterpret a verified link as a claim of a separate experience.
        if (parent and line.refs == [parent] and eligible.get(parent, {}).get("event")
                and audit.grounded == "present" and audit.personal == "current"
                and not audit.answers and not audit.life and not audit.execution and audit.request == "none"):
            return "", ""
        # A current invitation can refer to an open promise without asserting
        # a completed event. Its citation never authorizes an actuator.
        if (not read.recall and line.refs and not audit.answers
                and getattr(read, "action", "") == "inspect"
                and all(eligible.get(h, {}).get("status") == "open"
                        and eligible[h].get("event") == "promise" for h in line.refs)):
            return "", ""
        # A present-tense paraphrase can answer a recall question. Require
        # three independent selections and each literal in the actual line.
        agreed = set(audit.answers) == set(line.refs) == set(read.select)
        if not agreed or not line.refs or not all(
                explicit_answer(eligible.get(h, {}), line.speech) for h in line.refs):
            return "unsupported", "unconfirmed_present_answer"
    return "", ""


def speech_issue(audit, line, read, eligible):
    return speech_review_result(audit, line, read, eligible)[0]


def reported_topic(record, speech):
    if not (record.get("experience") or record.get("proposal")):
        return False
    topic = record.get("topic", "")
    return bool(topic and locate(topic, record.get("source", "")) and locate(topic, speech))


def explicit_answer(record, speech):
    """Only exact values or objects in a shared execution receipt can be literal answers."""
    value = record.get("value")
    if record.get("action"):
        obj = CATALOG.get(record.get("target"))
        value = obj.name if obj and record.get("shared") is True else None
    return bool(value and folded(value) in folded(speech))


RELATION = RELATIONSHIP_SCOPE + EXPOSURE_REVIEW + """
獨立記錄這一句帶來了什麼新資訊，不要猜測潛台詞。假設、轉述、共情、詢問、回顧已知事件填 none。
先確定原事件 parent 和它的狀態。對於 open 的承諾，只判斷有沒有報告實際結果，履行填 fulfillment，沒有履行填 breach，沒說結果填 none。
apology 僅當已經有 unresolved 的具體傷害，且玩家有向以寧明確表達歉意，quote 要含直接致歉的用語。敘述經過或感到自責不等於表達歉意。
有新承諾用 promise，承認背叛用 betrayal，首次承認曾違約用 breach。找不到唯一的原事件時 parent 留空。
agent=player/other/unclear，recipient=yining/other/unclear。quote 是證明事件的連續原文。
{"event":"none","parent":"","agent":"unclear","recipient":"unclear","quote":""}"""

LINKED = frozenset({"breach", "fulfillment", "apology"})
SIGNIFICANT = LINKED | {"promise", "betrayal", "breakup"}


OCCURRENCE = """
先區分這句話正在做的事和它提及的舊事。prior 是已經核實的事件，先核對角色、對象和時間。
若本輪道歉針對 prior 中的同一件事，新的行為是 apology。parent 填對應的 unresolved 編號，
quote 包含致歉本身。不要把解釋道歉的原因當作新一次傷害。只敘述、回顧同一事件，填 none。
若確有另一件獨立傷害，必須在 new_evidence 填逐字連續的原話，明確指出不同的對象、發生時點
或另一次獨立行為。單純改變措辭、補充舊事的細節或仍在延續都不是新的一次。無法區分填 none。
"""


def prior_incidents(read, audit, evidence):
    kinds = {read.event, audit.event} & {"betrayal", "breach", "breakup"}
    return {k: v for k, v in evidence.items() if v.get("event") in kinds}


def new_incident(vote, text, prior):
    clause = locate(vote.new_evidence, text)
    records = [row for row in prior.values() if row.get("event") == vote.event]
    return bool(records and clause and locate(clause, vote.quote)
                and all(not locate(clause, row.get("source") or "") for row in records))


PARENT_EVIDENCE = """
只判斷玩家現在的回應和哪一件既有事件有關。從 player 摘出能辨認那件事的連續原文，從 pending 中找
唯一可與之核對的原事件，抄出同一事件的原文片段。核對當事人、對象、行為和時段。不因只有一條記錄
就推定一定相關，不能只靠「那件事」或泛泛致歉相連。沒有明確對應或多個候選時 unique=false。
只輸出 {"unique":false,"parent":"","current":"","original":""}。
"""


class ParentEvidence(Data):
    unique: StrictBool
    parent: str
    current: str
    original: str

    def confirms(self, text, pending, vote):
        if not self.unique or self.parent != vote.parent or self.parent not in pending:
            return False
        source = pending[self.parent].get("source") or ""
        return (len(self.current.strip()) >= 2 and len(self.original.strip()) >= 2
                and bool(locate(self.current, text) and locate(self.original, source)))


def needs_event_review(read, audit, text):
    # A single confidence covers the entire analysis. Require an additional
    # independent, full-text vote before relying on a lower-confidence event.
    return (read.event in SIGNIFICANT and read.confidence < .88
            and audit.confirms(read, text) and not read.recall)


def disputed(read, audit, text):
    if read.who != "self" or not ({read.event, audit.event} & SIGNIFICANT):
        return False
    return not audit.confirms(read, text) or read.event in LINKED and read.link != audit.parent


def consensus(read, audit, other, text):
    """Two votes for the same act and target, including one exact quotation."""
    if other.event not in SIGNIFICANT:
        return read, audit
    candidate = read.model_copy(update=dict(event=other.event, link=other.parent))
    if not other.confirms(candidate, text):
        return read, audit
    if ((other.event, other.parent) == (read.event, read.link)
            or (other.parent == audit.parent and audit.confirms(candidate, text))):
        return candidate, audit.model_copy(update=other.model_dump())
    return read, audit


INSPECTION = """
獨立確認 player 是否此刻只請你一起查看、翻閱或檢視現場一件明確命名的物件。不能把回憶、假設、詢問經歷、
轉述、日後打算或要求另做別的事當成單一操作。從 available 找唯一目標。quote 必須抄寫完整原句，包含標點。
只輸出 {"target":"物件id","quote":"完整原句","immediate":true,"sole_request":true,"unconditional":true}。
"""


class NamedPoint(Data):
    """An independent reading of a single, unqualified in-room request."""
    target: str = Field(max_length=64)
    quote: str = Field(max_length=600)
    immediate: StrictBool
    sole_request: StrictBool
    unconditional: StrictBool

    def confirms(self, text, target):
        return (self.target == target and bool(target) and self.quote == text
                and self.immediate and self.sole_request and self.unconditional)


NAMED_POINT = """
只讀取 player 和 available。玩家是否明確請以寧現在用手指示一個直接點名的物品？
逐字複製整句原文含所有前後文及標點到 quote。target 只填被點名物品唯一 id，否則留空。
immediate 表示此時要以寧指出實物。sole_request 表示整句只有這個請求，禮貌問句也可以。
unconditional 只在沒有否定、撤回、假設、轉述、模仿、條件或將來安排時為 true。
查詢喜好、考記憶、僅問位置、想聽介紹、回顧操作或語義含糊都不授權。
只輸出 {"target":"","quote":"","immediate":false,"sole_request":false,"unconditional":false}。
"""


class GestureRequest(Data):
    owner: Literal["player", "yining", "other", "unclear"] = "unclear"
    intent: Literal["choose", "recall", "other"]
    quote: str = Field(max_length=600)
    immediate: StrictBool

    def confirms(self, text):
        return self.intent == "choose" and self.immediate and bool(text.strip()) and self.quote == text


GESTURE = """
只核對玩家原話有沒有請求此刻依個人偏好選出或指示實物，不看角色台詞，不選物件。
intent=choose 表示有明確選物請求，包含禮貌問句。僅詢問記憶、過去的選擇或事實填 recall。其餘填 other。
immediate 只在本人直接請求現在行動時為 true。假設、引用、否定、轉述及未來計畫一律 false。
owner 指所依據的偏好屬於誰。player 中第一人稱指玩家，第二人稱指以寧，留意前後句是否改換主詞或撤回請求。
quote 逐字複製完整 player（含全部標點、前後句及限定條件，不得只擷取動詞片段），無請求留空。只輸出 {"intent":"other","owner":"unclear","quote":"","immediate":false}。
"""


DISPLAY = """
只讀 player 本輪完整原話。獨立核對是否明確要求以寧現在用手指出按本人偏好選出的實物。
只有上述明確的實際指示才填 intent=choose、immediate=true。口頭推薦、詢問名稱、
純粹挑選、回憶、假設、引用、否定、撤回、條件或未來情況都填 intent=other、immediate=false。
owner 為偏好的所有人，玩家本人填 player，以寧填 yining，別人填 other，不明填 unclear。
quote 必須逐字複製全部 player，含所有標點與限制，不能只摘動作分句。只輸出 JSON，
欄位為 owner、intent、quote、immediate。
"""


class FeelingDraft(Data):
    event_ref: str = Field(max_length=16)
    speech: str = Field(max_length=80)
    kind: Literal["feeling", "reported_event", "both"] = "feeling"
    feeling: str = Field(default="", max_length=80)

    def valid_parts(self):
        if not self.speech.strip() or len(self.speech + self.feeling) > 80:
            return False
        if self.kind != "both":
            return not self.feeling
        return bool(self.feeling.strip()) and norm(self.speech) != norm(self.feeling)


FEELING_DRAFT = """
你是沈以寧。只處理玩家明確詢問 pending 中的單一事件。只輸出 {"kind":"feeling","event_ref":"對應的事件編號","speech":"一句自然口語","feeling":""}。
若只問你現在的感受，kind=feeling，只說一種主觀感受，不複述經過，不推測別人。
若只要求回想玩家曾說過的內容，kind=reported_event，只轉述該事件的「玩家原話」，主語換成「你」，不補前因、後果、動機或新細節。
同時問這件事的經過和你現在的心情，kind=both，speech 僅轉述上述原話，feeling 僅談你此刻符合 state 的感受。各自帶標點，接在一起讀，總共不超過八十字。其餘 kind 的 feeling 一律留空。
涉及其他話題、不同事件、要求動作、臆測或不能唯一對應已有事件，event_ref、speech 和 feeling 留空。不能提議或反問。
"""


class ReportReview(Data):
    linked: StrictBool = False
    asks_report: StrictBool
    supported: StrictBool
    actor_is_player: StrictBool
    event_ref: str = Field(max_length=16)
    source: str = Field(max_length=96)
    quote: str = Field(max_length=80)

    def confirms(self, line, pending):
        record = pending.get(self.event_ref, {})
        return (self.asks_report and self.supported and self.actor_is_player
                and bool(self.source.strip()) and self.source == record.get("source")
                and line.refs == [self.event_ref] and line.speech == self.quote)


REPORT_REVIEW = """
核對轉述是否有據。只輸出 {"asks_report":false,"supported":false,"actor_is_player":false,"event_ref":"","source":"","quote":""}。
asks_report：player 只要求回想自己曾告訴以寧的內容，而且唯一對應 pending 的一條紀錄。只問感受、其他事情、混合問題、要求操作或無法唯一判斷一律 false。
supported：speech 清楚轉述了這一件事，每個細節都有該筆「玩家原話」支持，沒有附加推測、動作、意願、承諾或新事實。
actor_is_player：speech 正確歸屬於對方曾經說的，沒有顛倒彼此或第三人的角色。
event_ref 填該條目編號。source 複製該條的完整「玩家原話」，quote 複製完整 speech，保留所有標點。無證據時留空。
"""


class FeelingReview(Data):
    asks_current_feeling: StrictBool
    only_current_feeling: StrictBool
    event_ref: str = Field(max_length=16)
    quote: str = Field(max_length=135)
    consistent: StrictBool

    def confirms(self, line, pending):
        return (self.asks_current_feeling and self.only_current_feeling
                and self.consistent and self.event_ref in pending and self.quote == line.speech
                and set(line.refs) <= {self.event_ref})


FEELING_REVIEW = """
逐項核對，必須填齊下面五個鍵。三個判斷各自填 JSON 布林值 true 或 false，不要用文字或數字。
asks_current_feeling：player 只問以寧此刻的感受嗎？過去事件可以是話題背景，但查問經過、時間、偏好、責任人或混合問題填 false。
only_current_feeling：speech 只表達以寧自己的當下主觀感受嗎？若包含具體經歷、推測別人、暗示之前或之後怎樣、承諾、行動或聲稱和好，填 false。
consistent：speech 的感受和 state 是否相容？不確定填 false。
event_ref：從 pending 的鍵選出 player 唯一指涉的未解事件。無法判斷填空字串。
quote：完整逐字複製 speech，保留標點。
只輸出 {"asks_current_feeling":false,"only_current_feeling":false,"consistent":false,"event_ref":"","quote":""}。
"""


class EventReview(Data):
    complete: StrictBool
    report: ReportReview
    feeling: FeelingReview


EVENT_REVIEW = """
獨立核對玩家問題及兩段台詞。先找出問題唯一涉及的 pending 事件，不要依台詞選事件。兩段各自填寫事件編號。
complete 僅在 player 同時問該事件的經過和以寧現在的心情、沒有其他要求、兩段恰好完整作答時為 true。多事件、要求操作、因果猜測或混淆當事人一律 false。
report 只查 speech。asks_report 核對問題有沒有要求回想玩家曾說的事，supported 核對每個細節都有同一筆玩家原話支持且無臆測，actor_is_player 核對主語。source 抄該筆完整玩家原話，quote 抄完整 speech。
feeling 只查 feeling。asks_current_feeling 核對問題是否還詢問以寧當下感受，only_current_feeling 核對是否只談以寧的主觀感受，不添加事實、承諾或推斷。consistent 核對感受是否符合 state。quote 抄完整 feeling。
只輸出 {"complete":false,"report":{"asks_report":false,"supported":false,"actor_is_player":false,"event_ref":"","source":"","quote":""},"feeling":{"asks_current_feeling":false,"only_current_feeling":false,"consistent":false,"event_ref":"","quote":""}}。布林值嚴格使用 true 或 false。不確定填 false。
"""


class Uncertainty(Data):
    stance: Literal["abstention", "assertion", "other"]
    answerable: StrictBool
    quote: str = Field(max_length=135)

    candidate: str = Field(default="", max_length=135)
    assumed_context: str = Field(default="", max_length=135)
    admission: str = Field(default="", max_length=135)

    def independent_clause(self, speech):
        """A suggestion must be a complete original clause, never a new assertion."""
        if self.answerable or self.quote != speech or self.candidate.strip():
            return ""
        segment = self.admission.strip().strip("。！？!?，,；;")
        clauses = re.split(r"[。！？!?，,；;]", speech)
        if (len(segment) < 3 or len(segment) > 36 or segment == speech.strip("。！？!?")
                or segment not in [s.strip() for s in clauses]):
            return ""
        return segment + "。"

    def matches(self, line):
        return (not self.answerable and not self.candidate.strip() and not self.assumed_context.strip()
                and self.stance == "abstention" and self.quote == line.speech)


ABSTENTION = """
直接核查整句。若回話只表明自己不知道、記不清或請求澄清，沒有提供候選答案、猜測、描述已知過去或聲稱對方從未告知，stance=abstention。
一句中有任何正面或負面事實主張、暗示答案、半猜半疑，都用 assertion。其他用 other。
evidence 必須直接支持問題所問的人、屬性和時間才算 answerable=true。僅有相關詞彙不足以回答。
把問題的前提和問題的答案分開核對。玩家問句裡提到的事件並非發生過的證明。若回話沿用未證實的經歷、時間、關係或猜測以前說過什麼，將暗示這個前提成立的原文逐字填入 assumed_context，包含當成時間背景、欲言又止和附帶反問。只有完全沒有這些暗示，或明確質疑整個前提，才留空。只否認某一個細節不等於否認整個前提。
admission 不同於 quote。只從回話中逐字摘出一句能獨立成立、純粹表示自己當下沒把握的完整分句，起訖均須在句首尾或標點處。不可保留原因、事情、對方有沒有說過的評斷。沒有就留空。
candidate 抄出回話給出的任何可能答案，包括反問、否定或猶豫中的具體候選，若完全沒有才留空。quote 須逐字複製完整回話。只輸出 {"admission":"","assumed_context":"","candidate":"","answerable":false,"stance":"other","quote":""}。"""


class Alternatives(Data):
    options: list[str] = Field(min_length=2, max_length=4)


ALTERNATIVES = """
你是沈以寧，正在和戀人說話。只用日常口語表達你自己現在記不清、不確定。
寫三種句法、開頭和長短都不同的說法。每種完整一句，約 6 至 24 個字。
不要引入任何情節、時間、物品、人物、候選答案、理由或否定事件，不反問、不指揮、不承諾。
只輸出 JSON 物件，options 欄位為字串陣列。
"""


class Admission(Data):
    quote: str = Field(max_length=135)
    uncertainty_only: StrictBool
    fact_free: StrictBool

    def accepts(self, speech):
        return self.uncertainty_only and self.fact_free and self.quote == speech


ADMISSION = """
獨立審查這一句是否只說話者自己現在不確定，且語句完整。不能判斷對方說沒說過，不能有任何人、物、時間、地點或事件的具體斷言、預設或猜測。不可含反問、指令或行動。
逐字抄寫整句，無法肯定填 false。只輸出 {"quote":"","uncertainty_only":false,"fact_free":false}。
"""


def states_values(line, eligible):
    """A reference to an entity does not prove a different property of it."""
    text = folded(norm(line.speech))
    for handle in line.refs:
        record = eligible.get(handle)
        if record is None:
            return False
        value = record.get("value")
        if not value:  # Event excerpts and scene observations are free text.
            continue
        if folded(norm(value)) not in text and not any(
                canonical == value and folded(norm(alias)) in text for alias, canonical in POLICY.aliases.items()):
            return False
    return True


def needs_stance_check(issue, audit, line, read, eligible):
    """Tentative guesses can masquerade as honest uncertainty in either direction."""
    unknown_answer = audit.grounded == "unknown" and getattr(read, "who", "") == "question"
    if (audit.life or audit._life_error or getattr(line, "history", ())
            or not (read.recall or unknown_answer) or line.refs or issue not in ("", "unsupported", "missing")):
        return False
    if set(read.select) & set(audit.answers) & eligible.keys():
        return False
    return bool(issue) or audit.grounded == "unknown"
