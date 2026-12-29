"""Separate evidence, quotation and failure domains for read-only questions.

The actor never grants a citation. A single independent pass votes on every
answer. Its verdict is useful even if a sibling question is unanswered.
Only a validated full line can go to a speculative audio ticket.
"""
import asyncio
from dataclasses import dataclass
from time import perf_counter
from types import SimpleNamespace
from typing import Literal

import httpx
from pydantic import Field, PrivateAttr, StrictBool

from . import acting, adjudication, answer_parts, episodes, oral, perspective, question_evidence, speech_scope, working
from . import answer_wire
from .answer_wire import Answer
from .contracts import Data
from .memory.anchors import locate
from .model_request import RequestBudget, request
from .story import norm
from .structured_output import live_format

REVIEW = """
你獨立檢查女友以寧的口語，只做判定。玩家原話中的我=玩家，草稿中的我=以寧、你=玩家。
intent 僅按玩家本輪意圖判定。即使舊事涉及情感、承諾或過去的更改，問已告知內容或目前感受仍填「只問舊事或感受」。提出新事實、新的關係變動、要求操作、訂正、承諾或隱私時填「需另審」。
每個 q 各有固定欄位。text 抄完整的連續回答原文（可含多分句，不同題不能重疊），漏答留空。草稿已按題分開時必須逐字核對各題整句。
subject 按草稿實際語義標明誰有這項屬性、經歷、陳述或執行動作，不能照填當前說話者。當初說過的話按原陳述人標註。親友、同學等都填第三人，並檢查屬於誰。以寧的當下感受才屬於「我（以寧）」，信任方向從以寧到玩家。
status=memory 只准使用該題 allowed 內的編號，refs 列實際依據。逐項核實人物、屬性、值、時間及事件來源，不能把節錄補成經歷。回答需涵蓋問到的細節，不能以相關話題代替。
status=feeling 只能回答此刻感受，依 state，不補造原因。status=unknown 僅限無直接證據且明確表示不確定，不能含猜測、否定前提、稱玩家沒說過。後兩者 refs=[]。
缺答、答非所問、人稱混淆、話語無據、杜撰背景、願望冒充事實、錯時段、承諾行動都填 reject。
standalone 只在 text 單獨說出意思不變、主詞明確、語氣完整且無額外斷言時 true。
whole 只在整句答全、相互一致、沒夾帶其他斷言、符合角色、可直接說出口時 true。全句有錯也要保留正確分項。
"""
ALTERNATIVE = """
先獨立完成原句判定。只針對錯誤或漏答，將一個能單獨說出的新答句及引用放在該題 alternative，另交獨立審查。原句正確就填空字串和 []。
不得把補答放入原句判定。補答只用該題允許的記錄，正確轉換人稱，無法回答時坦白不確定，當下感受照 state。使用自然口語，不反問，不加情節。
"""
REPAIR = """
你是以寧，對戀人說話。只回答 question_evidence 中列出的問題。每個 q 一句能獨立說出的口語短句，不加旁白。
每個 q 編號都是固定欄位，分別填 text 和 refs，不能合併或省略。記憶限該題 allowed 內的記錄，逐項保留具體細節，refs 填實際引用的 e 編號。
記錄裡玩家的「我」是你要稱呼的「你」，不要照抄人稱。不要把玩家的家人說成自己的。當下心情只看 state、refs=[]。
某項缺證據就只對那一項坦白沒把握，不猜、不否認前提。不要操作、反問、編造動機或附加新資訊。
"""


class Phrase(Answer):
    q: str = Field(max_length=4)


class Item(Phrase):
    alternative: Answer | None = None
    role: Literal["player", "yining", "other", "unknown"]
    status: Literal["memory", "feeling", "unknown", "reject"]
    standalone: StrictBool


class Vote(Data):
    readonly: StrictBool
    items: list[Item] = Field(max_length=6)
    whole: StrictBool


class Fix(Data):
    items: list[Phrase] = Field(max_length=6)


@dataclass(frozen=True)
class Checked:
    plan: question_evidence.QuestionEvidence
    items: tuple[Item | None, ...]
    whole: bool
    alternatives: tuple[Answer | None, ...] = ()

    def trace(self, trace):
        trace["answer_items"] = [item.status if item else "rejected" for item in self.items]
        trace["answer_candidates"] = [len(p.allowed) for p in self.plan.parts]


class Audit(oral.Audit):
    _checked: Checked = PrivateAttr()
    _preparation: asyncio.Task | None = PrivateAttr(default=None)

    def prepare(self, model, judge, view, trace, seconds):
        """Run only the unresolved subset alongside the independent input audit."""
        if self._checked.whole or seconds <= .4:
            return None
        line = SimpleNamespace(**view["以寧草稿"])
        _, missing = _split(self._checked, line)
        self._preparation = asyncio.create_task(asyncio.wait_for(
            recover(model, judge, view, self._checked, missing), seconds))
        trace["repair_overlap"] = True
        return self._preparation

    def complete_candidate(self, line, player, previous):
        return (self._checked.whole and _safe(line.speech, {"玩家原話": player}, previous)
                and set(self.answers) == set(line.refs))

    def records(self, line, book):
        if (not self._checked.whole or set(line.refs) != set(self.answers)
                or not set(line.refs) <= book.handles.keys()):
            return None
        records = [book.handles[h] for h in dict.fromkeys(line.refs)]
        if any(row.expires_at for row in records):
            return None
        return records


def scope_for(judge, source, book, view, trace):
    if (live_format(getattr(judge, "live_format", None)) != "json_schema"
            or not source or source.premise or source.disclosures or source.continuations
            or source.presentation == "show" or view.get("current_facts")
            or trace.get("source_unavailable") or trace.get("coverage_unverified")
            or view["以寧草稿"]["move"] != "speak" or not source.targets):
        return None
    return question_evidence.resolve(book, source, view["玩家原話"])


def _valid(part, item, frame, evidence):
    if not item.text.strip() or not acting.safe_text(item.text):
        return False
    if item.status == "feeling":
        return part.kind == "feeling" and item.role == "yining" and not item.refs
    if part.kind != "memory":
        return False
    if item.status == "unknown":
        return not item.refs
    if speech_scope.holder_conflict({"玩家原話": part.owner, "以寧草稿": {"speech": item.text}}):
        return False
    phrase = SimpleNamespace(speech=item.text, refs=item.refs)
    return bool(item.status == "memory" and item.refs and item.role != "unknown"
                and adjudication.states_values(phrase, evidence)
                and all(key in part.allowed and key in evidence and frame.get(key) == item.role
                        for key in item.refs))


def evaluate(plan, data, vote, line):
    """A duplicate id, overlap or invented quote cannot lend support to another answer."""
    if not vote.readonly:
        return None
    frame = perspective.speaker_frame(data["evidence"])
    items, spans = [], []
    speech = line["speech"]
    for i, part in enumerate(plan.parts):
        matches = [v for v in vote.items if v.q == f"q{i}"]
        item = matches[0] if len(matches) == 1 else None
        literal = locate(item.text.strip(), speech) if item else ""
        if not literal or not _valid(part, item, frame, data["evidence"]):
            items.append(None)
            continue
        items.append(item.model_copy(update={"text": literal}))
        spans.append(literal)
    if not answer_parts.complete([None] * len(spans), spans, speech):
        # Keep unique, isolated spans even if two siblings used the same words.
        for index, item in enumerate(items):
            if not item:
                continue
            start = speech.index(item.text)
            end = start + len(item.text)
            if (speech.count(item.text) != 1 or any(
                    start < speech.index(other) + len(other) and speech.index(other) < end
                    for other in spans if other != item.text) or spans.count(item.text) != 1):
                items[index] = None
    refs = list(dict.fromkeys(h for item in items if item for h in item.refs))
    whole = (all(items) and vote.whole and len(vote.items) == len(items)
             and set(refs) == set(line["refs"]) and len(refs) <= 6)
    audit = Audit(roles="aligned", grounded="memory" if refs else "unknown",
                  speech="ok" if whole else "missing", independent=whole, personal="current",
                  answers=refs if whole else [], answer_spans=spans if whole else [], life=[])
    suggested = {v.q: v.alternative for v in vote.items}
    audit._checked = Checked(plan, tuple(items), whole,
                             tuple(suggested.get(f"q{i}") for i in range(len(items))))
    return audit


def _context(plan, view):
    data = plan.restrict({k: view[k] for k in ("玩家原話", "evidence", "state", "player_profile")})
    # No actor choices, previous replies, room lore or unapproved evidence.
    data["voice"] = view["character"].get("voice", "")
    return data


async def _ask(model, prompt, data, schema, stage):
    size = len(data["question_evidence"])
    propose = schema is Vote and isinstance(data["以寧草稿"], str)
    wire = answer_wire.shape(size, check=schema is Vote, alternatives=propose)
    instruction = episodes.BOUNDARY + prompt + (ALTERNATIVE if propose else "")
    raw = await request(model, instruction, data, 360 + size * 130, stage=stage,
                        schema=wire, window=RequestBudget(model, attempts=1))
    return schema.model_validate(answer_wire.project(wire.model_validate_json(raw), size))


async def review(judge, plan, view, trace):
    start = perf_counter()
    line = view["以寧草稿"]
    data = _context(plan, view)
    data["以寧草稿"] = line["speech"]
    try:
        vote = await _ask(judge, REVIEW, data, Vote, "speech_review")
        result = evaluate(plan, data, vote, line)
        if result:
            result._checked.trace(trace)
            trace["initial_items"] = list(trace["answer_items"])
            trace["item_alternatives"] = sum(bool(a and a.text) for a in result._checked.alternatives)
        else:
            trace["requires_full_review"] = True
        return result
    except ValueError:
        trace["item_contract_invalid"] = True
    finally:
        trace["item_review_ms"] = round((perf_counter() - start) * 1000, 2)
        trace["speech_review_ms"] = trace["item_review_ms"]


def eligible(read, decision, line, trace):
    """No part vote can suppress a pending event, action, or input correction."""
    return bool(line and not line.history and not line.task and line.movement == "stay"
                and line.move == "speak" and read.who == "question" and not read.facts
                and read.event == read.action == read.page == read.plan[0] == "none"
                and not any((read.plan_execution, read.target, read.link, read.day, decision.event,
                             decision.action, decision.accepted, decision.replaces, decision.commitment,
                             decision.parent, trace.get("assessment"), trace.get("revision_context"),
                             trace.get("source_unavailable"), trace.get("coverage_unverified"),
                             trace.get("preference_request") == "choose")))


def _safe(speech, view, previous):
    return (0 < len(speech.strip()) <= 135 and acting.safe_text(speech)
            and norm(speech) != norm(view["玩家原話"]) and not working.repeated(speech, previous))


async def recover(model, judge, view, checked, missing):
    """Only the missing questions go to a new writer. Recheck each output independently."""
    subset = question_evidence.QuestionEvidence(tuple(checked.plan.parts[i] for i in missing))
    data = _context(subset, view)
    data["玩家原話"] = [part.span for part in subset.parts]
    suggestions = [checked.alternatives[i] for i in missing] if checked.alternatives else []
    if suggestions and all(p and p.text.strip() and acting.safe_text(p.text)
                           and set(p.refs) <= part.allowed for p, part in zip(suggestions, subset.parts)):
        # The proposed repair has no authority. A fresh reader below sees
        # neither the original draft nor its critic's conclusions or refs.
        draft = Fix(items=[Phrase(q=f"q{i}", **p.model_dump()) for i, p in enumerate(suggestions)])
    else:
        draft = await _ask(model, REPAIR, data, Fix, "part_repair")
    if {item.q for item in draft.items} != set(subset.hints()) or len(draft.items) != len(missing):
        return {}
    # Hide proposed ids from the reviewer. Require an exact actor/critic
    # match per part, so even equal unions cannot disguise a citation swap.
    proposals = {p.q: p for p in draft.items}
    data["以寧草稿"] = {q: p.text for q, p in proposals.items()}
    vote = await _ask(judge, REVIEW, data, Vote, "speech_review")
    if not vote.readonly or not vote.whole:
        return {}
    frame = perspective.speaker_frame(data["evidence"])
    result = {}
    for j, index in enumerate(missing):
        q = f"q{j}"
        matches = [v for v in vote.items if v.q == q]
        if len(matches) != 1:
            continue
        item = matches[0]
        if (item.standalone and proposals[q].text == item.text
                and set(proposals[q].refs) == set(item.refs)
                and _valid(subset.parts[j], item, frame, data["evidence"])):
            result[index] = item
    return result


def _split(checked, line):
    # Never cut a free-form sentence at an arbitrary model-selected word.
    # Only complete, independently speakable clauses can survive isolation.
    bounds = list(dict(answer_parts.coordinates(line.speech)).values())
    units = {line.speech[left:right] for left, _ in bounds for _, right in bounds if left < right}
    keep = {i: p for i, p in enumerate(checked.items)
            if p and p.standalone and p.text.strip(" ，。！？；,.;!?") in units
            and set(p.refs) <= set(line.refs)}
    missing = [i for i in range(len(checked.items)) if i not in keep]
    if not missing:
        # Even a set of individually valid fragments cannot undo the
        # independent reviewer's veto of the combined utterance.
        keep.clear()
        missing = list(range(len(checked.items)))
    return keep, missing


async def assemble(model, judge, view, audit, line, previous, trace, seconds):
    checked = audit._checked
    if audit.complete_candidate(line, view["玩家原話"], previous):
        return line
    keep, missing = _split(checked, line)
    trace["part_repair_count"] = len(missing)
    if seconds > .4 or audit._preparation and audit._preparation.done():
        try:
            task = audit._preparation or recover(model, judge, view, checked, missing)
            keep.update(await asyncio.wait_for(task, max(.01, seconds)))
        except (asyncio.TimeoutError, ValueError, OSError, httpx.HTTPError):
            trace["part_repair_failed"] = True
    trace["answer_items"] = [keep[i].status if i in keep else "rejected" for i in range(len(checked.items))]
    ordered = [keep[i] for i in sorted(keep)]
    speech = "。".join(i.text.rstrip("。；，,; ") for i in ordered)
    refs = list(dict.fromkeys(h for item in ordered for h in item.refs))
    if (not _safe(speech, view, previous) or len(refs) > 6
            or norm(speech) == norm(line.speech)):
        return None
    trace["partial_answer"] = len(ordered) != len(checked.items)
    return line.model_copy(update=dict(speech=speech, refs=refs, gaze="player", gesture="none"))
