"""Controlled review votes at the live HTTP boundary, without external calls."""

import asyncio
import json

import pytest

from test_episodes import app, ask, memories, state
from yining_agent import adjudication, episodes, reading_recovery


def instrument(model, *, failure=None, reclassify=False):
    original = model._complete
    proposals, votes = [], []

    async def complete(job):
        instruction = job["messages"][0]["content"]
        payload = json.loads(job["messages"][-1]["content"])
        if instruction == reading_recovery.reassess("confirmed_event"):
            proposals.append(payload)
            if failure == "timeout":
                raise asyncio.TimeoutError
            if failure == "injection":
                return json.dumps(dict(appraisal=[9] * 8, feeling=[0] * 8, reliability=9,
                                       action="lamp_on", event="care"))
        if instruction.startswith(episodes.BOUNDARY + adjudication.INPUT):
            votes.append(payload)
            result = json.loads(await original(job))
            result.update(event="betrayal", action=False, mind=reclassify)
            if len(votes) == 2:
                # An attempted permission expansion must be ignored. A reviewer
                # may not undo a previously accepted fact either.
                result.update(mind=True, threat_review=7, approved=[], action=True)
                if failure == "disagree":
                    result["event"] = "breakup"
                elif failure == "parent":
                    result["parent"] = "e5"
                elif failure == "reject":
                    result["mind"] = False
            return json.dumps(result)
        return await original(job)

    model._complete = complete
    return proposals, votes


@pytest.mark.parametrize("reclassify", [False, True])
def test_fresh_review_only_restores_the_new_affect(reclassify):
    with app() as (client, model):
        text = "我喜欢喝红茶。其实我还在和另一位同学交往。"
        proposals, votes = instrument(model, reclassify=reclassify)
        model.arbitration = dict(event="betrayal", quote=text, agent="player", recipient="yining")
        model.secondary = dict(subjects={"0": "我"}, spans={"0": "我喜欢喝红茶"})
        trace, frames, _ = ask(client, model, text, event="breach" if reclassify else "betrayal",
                               action="inspect", target="book_01",
                               facts=[["我", "飲品偏好", "红茶", "add", "", "drink"]],
                               plan=["propose", "", "一起看书", "明天", 2])
        assert len(proposals) == 1 and proposals[0]["confirmed_event"] == "betrayal"
        assert len(votes) == 2 and "confirmed_event" not in votes[1]
        assert votes[0]["candidate"]["feeling"]["sadness"] == 0
        assert votes[1]["candidate"]["feeling"]["sadness"] == 5
        assert "threat" not in votes[1]["candidate"]["appraisal"]
        assert trace["affect_reassessment"] == "accepted" and trace["affect_status"] == "accepted"
        assert trace["threat_assessment"]["source"] == "independent_review"
        assert trace["threat_assessment"]["selected"] == 7 and not trace.get("affect_unavailable")
        assert trace["story_event"] == "betrayal" and not frames[-1]["actions"]
        assert trace["fact_results"] == ["ADD"]
        minds = [item["perspective"] for item in memories(client) if item.get("perspective")]
        assert len(minds) == 1 and minds[0]["progress"] == "none"
        assert state(client)["relationship"]["cognitive_jealousy"] > .05
        assert state(client)["affect"]["sadness"] > 0


@pytest.mark.parametrize("failure,reason", [
    ("disagree", "event_mismatch"), ("parent", "event_mismatch"), ("reject", "rejected"),
    ("timeout", "timeout"), ("injection", "unavailable"),
])
def test_retry_failure_preserves_confirmed_event_without_scores(failure, reason):
    with app() as (client, model):
        old = state(client)
        proposals, votes = instrument(model, failure=failure)
        trace, frames, _ = ask(client, model, "我背着你和别人交往了。", event="betrayal")
        assert len(proposals) == 1 and len(votes) == (1 if failure in ("timeout", "injection") else 2)
        assert trace["affect_reassessment"] == reason and trace["affect_unavailable"]
        assert trace["threat_assessment"]["selected"] is None
        assert trace["story_event"] == "betrayal" and not frames[-1]["actions"]
        assert sum(row["value"] == "betrayal" for row in memories(client)) == 1
        assert not any(row.get("perspective") for row in memories(client))
        assert state(client)["relationship"] == old["relationship"]
        assert state(client)["affect"] == old["affect"]


def test_unsupported_classification_gets_no_reassessment():
    with app() as (client, model):
        proposals, _ = instrument(model)
        trace, _, _ = ask(client, model, "我室友有了新的对象。", event="betrayal", who="other")
        assert not proposals and not trace["story_event"]
