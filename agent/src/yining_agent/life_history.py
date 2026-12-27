"""Keep authored character history distinct from mutable player memories.

A model decides whether a statement follows from a source. Code checks that
the source was in this turn's authorised view and the cited passages are real.
No dialogue, planned event or inferred mental state can enter the source set.
"""
import asyncio
import re
from typing import Literal

import httpx
from pydantic import Field, StrictBool

from .contracts import Data
from .memory.anchors import folded, locate


def _identity(card):
    """Only public authored identity, not the player's profile or the role prompt."""
    identity = card.get("identity") or {}
    return tuple(str(identity[k]) for k in ("name", "name_en", "age", "hometown", "occupation", "origin")
                 if identity.get(k))


def character(card, *, critic=False):
    """Expose the same source IDs to the actor and the independent reviewer."""
    author = card.get("author", {})
    life = {k: card[k] for k in ("bio", "day", "routine", "anchor") if card.get(k)}
    life.update({k: author[k] for k in ("past", "meeting", "turning") if author.get(k)})
    # Keep style guidance separate. In particular, example reactions and the
    # hypothetical reconciliation scene are not things Yining has done.
    fields = ("identity", "interests", "limits", "voice")
    if not critic:
        fields += ("address", "vulnerability", "delivery", "aspiration")
    # Surface a closed set of identifiers. Even a list of interests is
    # cited by its field name, never by inventing a database handle.
    keys = [*life, *(["interests"] if card.get("interests") else [])]
    if _identity(card):
        keys.append("identity")
    return dict(life=life, life_keys=keys, **{k: card[k] for k in fields if card.get(k)})


def _sources(view, key):
    card = view.get("character", {})
    if key == "identity":
        return _identity(card)
    if key == "interests":
        return card.get("interests", ())
    if key in card.get("life", {}):
        return (card["life"][key],)
    # semantic.scene projects the first authorised line of each prop, excluding
    # quiz distractors, and only includes keepsakes after discovery. Do not
    # consult the global scene or a later revision of the story during review.
    for obj in view.get("scene", {}).get("objects", ()):
        if key == obj.get("id"):
            return tuple(obj.get(field) for field in ("canon", "background", "keepsake"))
    return ()


def _letters(text):
    return "".join(ch for ch in folded(text).casefold() if ch.isalnum())


def _terms(text):
    text = _letters(text)
    return {text[i:i+2] for i in range(len(text) - 1)}


def source_index(view):
    """Locate candidates in the critic's own snapshot. Never grant a citation."""
    speech = view.get("以寧草稿", {}).get("speech")
    if not isinstance(speech, str) or not (terms := _terms(speech)):
        return {}
    keys = dict.fromkeys(view.get("character", {}).get("life_keys", ()))
    for obj in view.get("scene", {}).get("objects", ()):
        if obj.get("id"):
            keys[obj["id"]] = None
    ranked = []
    for key in keys:
        # Keep whole original sentences. Even the best match may be a
        # contradiction, or a different speaker describing the same item.
        matches = ((len(terms & _terms(sentence)), sentence)
                   for text in _sources(view, key) if isinstance(text, str)
                   for sentence in re.split(r"[。\n]", text) if 2 <= len(sentence) <= 120)
        score, sentence = max(matches, default=(0, ""))
        if score >= 2:
            ranked.append((score, key, sentence))
    return {key: sentence for _, key, sentence in sorted(ranked, reverse=True)[:3]}


def check(view, claims):
    """Check verbatim references; unrelated real passages must not be enough.

    A shared term is a minimum anchor, not proof of entailment. The reviewer
    separately checks actor, time and all details. Executed actions and player
    testimony remain subject to the ordinary e-reference and receipt checks.
    """
    speech = view["以寧草稿"]["speech"]
    for claim in claims:
        # New wire format uses a key into the immutable turn snapshot.
        # The model need not transcribe a second copy of the source text.
        if isinstance(claim, str):
            sources = [item for item in _sources(view, claim) if isinstance(item, str) and item]
            if not sources:
                return "life_source"
            if not any(_terms(speech).intersection(_terms(item)) for item in sources):
                return "life_anchor"
            continue
        fragment, key, quote = claim
        if not locate(fragment, speech):
            return "life_fragment"
        if not key or not any(isinstance(s, str) and locate(quote, s) for s in _sources(view, key)):
            return "life_source"
        if not _terms(fragment).intersection(_terms(quote)):
            return "life_anchor"
    return ""


CLAIM_REVIEW = """
獨立審核以寧這句話中的生活史、固定習慣、身分與物件來歷。唯一可用事實是 sources 中原文。
player 和 premise 是提問，不是事實。逐字把 speech 分成連續片段，每個獨立斷言一片。
尤其拆開轉折、附加的時間、地點、身分、動機和行為。不得跨句合併。語助詞和標點跟前後詞放同一片。拼回所有片段必須覆蓋整句，不准省略或改寫。
逐片輸出四個字串 [台詞片段,類別,來源代號,最短充分的連續原文]。
fact：直接支持的肯定陳述或暗示。人名與物件相同不足以證明行為。逐一核實動詞、動作方式、身體姿勢及神態，任何額外的動作或修飾一律 missing。引用包含同一關鍵詞的完整原句，不能只摘代詞。不得從習慣推出特定經歷。
denial：斷言從沒做過、沒在某處、某事未發生等，這個片段本身必須完整出現在來源原文，包含否定述語和對象。
missing：沒有直接支持的肯定、否定或預設。已知某段經歷不排除其他經歷，沒記載也不代表沒發生。
unknown：只說此刻沒把握，沒有接受前提，也沒有否定經歷。current：當下感受、願望、假設、招呼或無事實前提的提問。
shared：本次已另核對的玩家事實、其他人的資料或有回執的共同經歷，僅當 shared_refs=true 且 confirmed_records 直接支持才可用，不能用來證明以寧本人的生活史。不要把玩家的偏好或物品誤作角色的設定。
只有 fact、denial 需要來源代號和原文，其餘兩欄都填空字串。
只有台詞直接或間接承認未證實的前提，或無據否認它，unsupported_premise 才為 true。如果 sources 有直接證據就不是未證實前提。只表示自己不確定也不算承認。
只輸出 JSON。{"parts":[["台詞片段","fact","來源代號","來源原文"]],"unsupported_premise":false}
"""


Kind = Literal["fact", "denial", "unknown", "current", "missing", "shared"]
_END = re.compile(r"[。！？!?；;\n]+")


class ClaimReview(Data):
    """Each span has its own provenance; one supported sentence cannot cover a suffix."""

    parts: list[tuple[str, Kind, str, str]] = Field(min_length=1, max_length=16)
    unsupported_premise: StrictBool

    def reason(self, view):
        if self.unsupported_premise:
            return "life_premise"
        if _letters("".join(p[0] for p in self.parts)) != _letters(view["speech"]):
            return "life_coverage"
        # Keep boundaries from the actual line. A reviewer dropping punctuation
        # must not turn two sentences into one claim with only one source.
        ends = set()
        offset = 0
        for span, *_ in self.parts:
            offset += len(_letters(span))
            ends.add(offset)
        if any(len(_letters(view["speech"][:p.start()])) not in ends
               for p in _END.finditer(view["speech"]) if p.start()):
            return "life_coverage"
        cited = set()
        # Check the original commas too, even if the judge drops the punctuation.
        clauses = []
        start = 0
        for piece in re.split(r"[，,。！？!?；;\n]+", view["speech"]):
            token = _letters(piece)
            if len(token) >= 4:
                clauses.append((start, start + len(token), token))
            start += len(token)
        offset = 0
        for span, kind, key, quote in self.parts:
            start, offset = offset, offset + len(_letters(span))
            if not _letters(span):
                return "life_fragment"
            if kind == "missing":
                return "life_unsupported"
            if kind == "shared" and not view["shared_refs"]:
                return "life_scope"
            if kind not in ("fact", "denial"):
                if key or quote:
                    return "life_scope"
                continue
            if not any(locate(quote, item) for item in view["sources"].get(key, ())):
                return "life_source"
            anchors = _terms(quote)
            if not _terms(span).intersection(anchors):
                return "life_anchor"
            if any(not _terms(part).intersection(anchors) for left, right, part in clauses
                   if start <= left and right <= offset):
                return "life_anchor"
            # A positive statement mentioning the same object is never enough to
            # license a denial. Preserve the entire quoted negative predicate.
            if kind == "denial" and _letters(span) not in _letters(quote):
                return "life_denial"
            cited.add(key)
        if view["sources"] and not cited:
            return "life_disagreement"
        return ""


def can_reconstruct(source, read, verdict, reason, card):
    """A critic citing a real character key can flag a missed biography question."""
    if not source or source.question == "prop":
        return False
    if source.question == "biography":
        return True
    return bool(read.who == "question" and verdict and verdict.life_keys
                and reason.startswith("life_") and verdict.life_keys.intersection(character(card)["life_keys"]))


def exact_statement(speech, sources):
    """Only a complete, unique authored sentence can replace span extraction.

    A substring could lose its owner, a qualifier or a negation. Keep every
    character except a final declarative stop. The independent speech and
    speaker review is still mandatory before entering this path.
    """
    if len(sources) != 1:
        return False
    text = speech.strip().removesuffix("。")
    if not text or not text[-1].isalnum() or _END.search(text):
        return False
    return sum(segment.strip() == text for entry in next(iter(sources.values()))
               for segment in re.split(r"[。\n]", entry)) == 1


async def verify(judge, audit, packet, line, verdict, source, trace):
    """Recheck only authored or biography-sensitive replies before playback.

    The first pass selects source handles. The second pass has no access to
    character style guidance, model votes, unrelated dialogue or player records.
    """
    keys = verdict.life_keys
    setting = (getattr(source, "question", None) in ("biography", "prop")
               or any(kind == "setting" for kind, _ in getattr(source, "questions", ())))
    if not keys and not setting:
        return ""
    view = dict(character=character(packet["character"], critic=True), scene=packet["scene"])
    sources = {key: [s for s in _sources(view, key) if isinstance(s, str) and s]
               for key in sorted(keys)}
    if any(not sentences for sentences in sources.values()):
        return "life_source"
    if (keys and not line.refs and not getattr(source, "premise", "")
            and len(getattr(source, "questions", ())) <= 1
            and verdict.personal == "history" and verdict.speech == "ok"
            and verdict.roles == "aligned" and not verdict.execution
            and not verdict.answers and keys == set(getattr(line, "history", ()))
            and exact_statement(line.speech, sources)):
        trace["life_exact"] = True
        return ""
    evidence = dict(speech=line.speech, player=packet["player"], premise=getattr(source, "premise", ""),
                    shared_refs=bool(line.refs), sources=sources)
    if line.refs:
        # Cross-domain questions need the already checked player evidence.
        # Never expose the whole directory, or let it authorize autobiography.
        allowed = ("subject", "owner", "attribute", "value", "day", "event", "source",
                   "action", "target", "shared", "observed_target")
        records = packet.get("evidence", {})
        evidence["confirmed_records"] = [{k: row[k] for k in allowed if k in row}
                                         for h in line.refs if (row := records.get(h))]
        evidence["shared_refs"] = bool(evidence["confirmed_records"])
    try:
        result = await asyncio.wait_for(audit(judge, CLAIM_REVIEW, evidence, ClaimReview,
                                              trace, "life_review_ms"), timeout=4.)
    except (ValueError, OSError, httpx.HTTPError, asyncio.TimeoutError):
        return "life_unverified"
    trace["life_segments"] = len(result.parts)
    return result.reason(evidence)


EXTRACT_ANSWERS = """
你是沈以寧。只處理你自己的人物設定問題，sources 是唯一授權的定稿。逐項核實 questions 中的前提和答案。
來源從旁觀者角度寫你，回答要從「我」的角度對眼前的戀人說。說一句自然、有主語和動詞的完整口語，保留生活裡具體的一個細節。避免只念名詞、清單或報資料。
每個問題必須恰好一個答案，依照 questions 的順序，不按來源順序。格式為二個字串 [簡短台詞,來源句編號]。有直接答案時依唯一一條定稿原句回答，保留原文關鍵詞，不要重述提問。只需填該句編號，不必重抄證據。不要補充前因、行為、想法或情節。
資料不足的那一項第一欄仍要寫完整的一句話表達自己沒有把握，只有第二欄來源填空字串。不重複問題假定的內容，不能肯定或否認該事件。不要說「那次」「當時」，不要編原因。每項是一個獨立短句。
只輸出 JSON 物件，欄位 answers 是二維陣列，每列各有兩個欄位。只用 sources 實際給出的編號或空字串。回應有依據的問題時，保留原詞，用能獨立理解的短句；另一項不知道就單獨表達不確定，不用代詞回指未證實的經歷。
"""

REVIEW_ANSWERS = """
獨立對照每個問題、台詞及原始 sources。按順序對每項給一個判定，逐字抄錄台詞，不改寫。每個肯定或否定都必須由它自己的 key 對應的 quote 充分支持，錯引也算 invalid。只有核對能不能回答時才看全部來源。
fact 表示每個細節都有原文直接支持，已回答所問內容，主體正確，無臆測。denial 僅限原文明確否認。
台詞中的「我」是以寧，旁白來源可能以名字或第三人稱指以寧。若台詞也以第三人稱談以寧本人，填 invalid。
unknown 只允許在資料確實不夠時說自己不確定，沒有重複、接受或否定無依據的前提。前一項答了不代表另一項也有證據。
逐題核對。若該項問的是完全未記載的經歷，沒有來源編號、只說沒把握的完整短句應判 unknown；不必重述該問的任何字，重述反而可能接受未證實的假設。
只處理以寧個人經歷與身分。問玩家資料或過往互動、當下感受、命令、漏答已知的事、無關、額外斷言、說錯人、稱呼錯誤、離開角色或提到設定資料一律 invalid。
只輸出 JSON 物件，欄位 checks 是二維陣列。對每一個 proposal 都要輸出 [台詞,類別]，數量必須等於 proposals 的長度。類別只准 fact/denial/unknown/invalid。
"""


class AuthoredDraft(Data):
    answers: list[tuple[str, str, str]] = Field(min_length=1, max_length=6)

    def spoken(self, speaker):
        """Project an explicit narrator subject before the independent review.

        Only a verbatim predicate of the named speaker can change perspective.
        Never turn an ambiguous third party's history into the speaker's own.
        """
        if not speaker:
            return self
        names = [speaker]
        if len(speaker) == 3 and speaker.isalpha():
            names.append(speaker[1:])
        rows = []
        for text, key, quote in self.answers:
            text = text.strip()
            prefix = next((p for p in [*names, "她", "他"] if text.startswith(p)), "")
            if prefix:
                predicate = text[len(prefix):].rstrip("。！？!?")
                if not predicate or not any(folded(quote).startswith(folded(n + predicate)) for n in names):
                    raise ValueError("ambiguous_narrator")
                text = "我" + text[len(prefix):]
            rows.append((text, key, quote))
        return AuthoredDraft(answers=rows)


def passage_index(sources):
    passages = {}
    for key, entries in sources.items():
        for entry in entries:
            if not isinstance(entry, str):
                continue
            for segment in _END.split(entry):
                if _letters(segment):
                    passages[f"s{len(passages)}"] = (key, segment.strip())
    return passages


class IndexedDraft(Data):
    answers: list[tuple[str, str]] = Field(min_length=1, max_length=6)

    def resolve(self, passages):
        if any(ref and ref not in passages for _, ref in self.answers):
            raise ValueError("unknown_passage")
        return AuthoredDraft(answers=[(line, *passages.get(ref, ("", ""))) for line, ref in self.answers])

    async def complete_unknowns(self, model, audit, trace):
        """A missing line cannot approve itself or suppress a supported sibling.

        Generate wording without the question. AuthoredReview still checks
        whether each question was answerable and the full proposed answer.
        """
        from . import adjudication

        if all(text.strip() or key for text, key in self.answers):
            return self
        variants = await audit(model, adjudication.ALTERNATIVES, {}, adjudication.Alternatives,
                               trace, "life_draft_ms")
        choices = iter(dict.fromkeys(s.strip() for s in variants.options if 2 <= len(s.strip()) <= 36))
        return IndexedDraft(answers=[(text if text.strip() or key else next(choices, ""), key)
                                     for text, key in self.answers])


class AuthoredReview(Data):
    checks: list[tuple[str, Literal["fact", "denial", "unknown", "invalid"]]] = Field(min_length=1, max_length=6)

    def approved(self, questions, draft, sources):
        """A source for one question never supports a different reply by proximity."""
        if len(questions) != len(draft.answers) or len(self.checks) != len(questions):
            return False
        for (line, key, quote), (copy, kind) in zip(draft.answers, self.checks):
            if kind == "invalid" or not _letters(line) or folded(line.strip().rstrip("。")) != folded(copy.strip().rstrip("。")):
                return False
            if kind == "unknown" and (key or quote):
                return False
            passages = {key: sources[key]} if key in sources else {}
            verdict = ClaimReview(parts=[(line, kind, key, quote)], unsupported_premise=False)
            if verdict.reason(dict(speech=line, sources=passages, shared_refs=False)):
                return False
        return True


async def reconstruct(model, judge, audit, packet, questions, trace):
    """Read-only exception path. Neither proposal nor reviewer sees rejected prose or player records."""
    card = character(packet["character"], critic=True)
    sources = {k: list(_sources({"character": card}, k)) for k in card["life_keys"]}
    view = dict(questions=questions, player=packet["player"], sources=sources)
    try:
        passages = passage_index(sources)
        indexed = dict(view, sources={ref: text for ref, (_, text) in passages.items()})
        proposal = await audit(model, EXTRACT_ANSWERS, indexed, IndexedDraft, trace, "life_draft_ms")
        if len(proposal.answers) != len(questions):
            trace["authored_rejection"] = "length"
            return ""
        complete = await proposal.complete_unknowns(model, audit, trace)
        draft = complete.resolve(passages).spoken(card.get("identity", {}).get("name", ""))
        lines = [part[0] for part in draft.answers]
        proposals = [dict(speech=text, key=key, quote=quote) for text, key, quote in draft.answers]
        result = await audit(judge, REVIEW_ANSWERS, dict(view, proposals=proposals),
                             AuthoredReview, trace, "life_review_ms")
        if result.approved(questions, draft, sources):
            trace["authored_parts"] = [kind for _, kind in result.checks]
            trace["authored_keys"] = [key for _, key, _ in draft.answers]
            return "。".join(s.strip().rstrip("。") for s in lines) + "。"
        trace["authored_rejection"] = "evidence"
        trace["authored_counts"] = [len(questions), len(lines), len(result.checks)]
        trace["authored_verdicts"] = [kind for _, kind in result.checks]
    except (ValueError, OSError, httpx.HTTPError, asyncio.TimeoutError):
        trace["authored_rejection"] = "unavailable"
    return ""
