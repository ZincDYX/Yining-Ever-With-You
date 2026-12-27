"""One isolated redraft and one review for a single unresolved event."""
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


async def reviewed_event(model, judge, packet, line, eligible, trace, *, request, audit):
    pending = {k: v for k, v in eligible.items() if v.get("event") and v.get("status") == "unresolved"}
    if not pending:
        return None
    view = dict(player=packet["player"], state=packet["state"], pending=perspective.views(pending))
    trace["feeling_route"] = "redraft"
    try:
        # Do not show either model the earlier rejected dialogue or selections.
        response = await asyncio.wait_for(request(
            model, episodes.BOUNDARY + adjudication.FEELING_DRAFT, view, 145), timeout=3.)
        draft = adjudication.FeelingDraft.model_validate_json(response)
        speech = draft.speech + draft.feeling
        if (draft.event_ref not in pending or not draft.valid_parts() or not acting.safe_text(speech)
                or norm(speech) == norm(packet["player"])):
            return None
        if draft.kind != "feeling" and not pending[draft.event_ref].get("source"):
            return None
        candidate = line.model_copy(update=dict(speech=speech, refs=[draft.event_ref],
                                                gesture="none", movement="stay", gaze="player"))
        message, schema = _REVIEWS[draft.kind]
        evidence = dict(view, speech=draft.speech)
        if draft.kind == "both":
            evidence["feeling"] = draft.feeling
        vote = await asyncio.wait_for(audit(
            judge, message, evidence, schema, trace, "feeling_review_ms"), timeout=3.)
        return candidate if _verified(vote, candidate, draft, pending, trace) else None
    except (ValueError, OSError, httpx.HTTPError, asyncio.TimeoutError) as exc:
        trace["event_recovery_error"] = type(exc).__name__
        trace["feeling_verified"] = False
        return None
