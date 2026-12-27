"""Isolated review of an event or a source-linked exchange and current affect."""
import asyncio

import httpx

from . import acting, adjudication, episodes, perspective
from .story import norm


_REVIEWS = {
    "reported_event": (adjudication.REPORT_REVIEW, adjudication.ReportReview),
    "feeling": (adjudication.FEELING_REVIEW, adjudication.FeelingReview),
    "both": (adjudication.EVENT_REVIEW, adjudication.EventReview),
}


def _verified(vote, line, draft, pending, trace):
    """Each part must be valid in isolation and concern the same event."""
    combined = isinstance(vote, adjudication.EventReview)
    if combined or isinstance(vote, adjudication.ReportReview):
        report = vote.report if combined else vote
        fact = line.model_copy(update={"speech": draft.speech})
        trace["report_verified"] = report.confirms(fact, pending)
        if not combined:
            return trace["report_verified"]
    feeling = vote.feeling if combined else vote
    affect = line.model_copy(update={"speech": draft.feeling}) if combined else line
    trace["feeling_review"] = dict(
        asks_current_feeling=feeling.asks_current_feeling,
        only_current_feeling=feeling.only_current_feeling,
        subject_match=feeling.event_ref == draft.event_ref,
        verbatim=feeling.quote == affect.speech, consistent=feeling.consistent)
    trace["feeling_verified"] = feeling.confirms(affect, pending)
    if combined:
        trace["event_complete"] = vote.complete
        return vote.complete and trace["report_verified"] and trace["feeling_verified"]
    return trace["feeling_verified"]


_LINK = """
這裡只處理一組已核實的前後事件。pending 是原事件，followup 是有明確記錄指向它的後續回應，
兩者屬於同一件事。後續的回應不代表原事件已解決，也不證明當事人的動機。
只有問題要求回想原事件與後續回應的關聯才作答。event_ref 和 source 都取原事件，
speech 只需轉述當時具體說了什麼，不補充後續細節。若同時問感受，分開查證和表達。
與其餘要求衝突時留空或拒絕，不可自行替換事件。
"""


def linked_sources(eligible, required):
    """A source can survive a status transition. Proximity alone never links two events."""
    if len(required) != 2 or not set(required) <= eligible.keys():
        return None
    for child in required:
        entry = eligible[child]
        parents = entry.get("parents", ())
        if len(parents) != 1 or parents[0] == child or parents[0] not in required:
            continue
        origin = eligible[parents[0]]
        if (entry.get("event") and origin.get("event") and entry.get("source") and origin.get("source")
                and origin.get("status") in ("acknowledged", "closed", "unresolved", "open")
                and 0 < origin.get("order", 0) < entry.get("order", 0)):
            return parents[0], child
    return None


async def reviewed_event(model, judge, packet, line, eligible, trace, *, request, audit, required=()):
    pair = linked_sources(eligible, required)
    if pair:
        pending = {pair[0]: eligible[pair[0]]}
    elif len(required) > 1:
        # A single-event redraft can never satisfy unrelated evidence requirements.
        return None
    else:
        pending = {k: v for k, v in eligible.items() if v.get("event") and v.get("status") == "unresolved"}
    if not pending:
        return None
    view = dict(player=packet["player"], state=packet["state"], pending=perspective.views(pending))
    instruction = _LINK if pair else ""
    if pair:
        view["followup"] = perspective.views({pair[1]: eligible[pair[1]]})
        trace["linked_review"] = True
    trace["feeling_route"] = "redraft"
    try:
        # Do not show either model the earlier rejected dialogue or selections.
        response = await asyncio.wait_for(request(
            model, episodes.BOUNDARY + adjudication.FEELING_DRAFT + instruction, view, 145), timeout=3.)
        draft = adjudication.FeelingDraft.model_validate_json(response)
        speech = draft.speech + draft.feeling
        if (draft.event_ref not in pending or not draft.valid_parts() or not acting.safe_text(speech)
                or norm(speech) == norm(packet["player"])):
            return None
        if pair and draft.kind == "feeling":
            return None
        if draft.kind != "feeling" and not pending[draft.event_ref].get("source"):
            return None
        candidate = line.model_copy(update=dict(speech=speech, refs=[draft.event_ref],
                                                gesture="none", movement="stay", gaze="player"))
        message, schema = _REVIEWS[draft.kind]
        evidence = dict(view, speech=draft.speech)
        if draft.kind == "both":
            evidence["feeling"] = draft.feeling
        if pair:
            instruction += ("請在轉述核對的物件額外填布林值 linked（雙段時放在 report 內）。"
                            "只在問題確實需要追溯 followup、該筆 parents 指向原事件且台詞正確說清原事件時填 true。")
        vote = await asyncio.wait_for(audit(
            judge, message + instruction, evidence, schema, trace, "feeling_review_ms"), timeout=3.)
        if pair:
            report = vote.report if isinstance(vote, adjudication.EventReview) else vote
            if not report.linked:
                return None
        if not _verified(vote, candidate, draft, pending, trace):
            return None
        # The verbatim source check above is on the original event. Only
        # after it succeeds can we include the verified reply as its context.
        return candidate.model_copy(update={"refs": list(pair)}) if pair else candidate
    except (ValueError, OSError, httpx.HTTPError, asyncio.TimeoutError) as exc:
        trace["event_recovery_error"] = type(exc).__name__
        trace["feeling_verified"] = False
        return None
