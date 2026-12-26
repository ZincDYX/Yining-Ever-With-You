"""Fault isolation in the live episode pipeline. No external calls."""
import asyncio
import json

import pytest

from test_episodes import app, ask, memories, state
from yining_agent import episodes, reading_recovery


@pytest.mark.parametrize("invalid", [
    {"appraisal": [7, 2, 1, -1, 2, 4, 0, 0]},
    {"feeling": [1, 0, 0, 1, 0, -4, 0, 1]},
    {"appraisal": {"valence": 2}},
    {"feeling": None},
    {"reliability": True},
])
def test_replace_only_appraisal_on_malformed_rating(invalid):
    with app() as (client, model):
        complete = model._complete
        prompts = []

        async def repair(job):
            if "只重新評估" in job["messages"][0]["content"]:
                prompts.append(job)
                return json.dumps(dict(appraisal=[8, 5, 9, 6, 6, 5, 0, 3],
                                       feeling=[4, 0, 0, -1, 3, 5, 2, 2], reliability=1))
            return await complete(job)

        model._complete = repair
        trace, frames, _ = ask(client, model, "我想陪你一起整理書桌。", update=invalid, event="care")
        assert len(prompts) == 1 and trace["affect_recovered"] and not trace["error"]
        assert trace["story_event"] == "care" and frames[-1]["provider"].startswith("chat:")
        assert any((r.get("perspective") or {}).get("reliability") == 1 for r in memories(client))
        assert model.review_input["candidate"]["feeling"]["joy"] == 4


@pytest.mark.parametrize("response", ["{", "{}", '{"reliability":1,"facts":[]}', "timeout"])
def test_unknown_emotion_is_not_a_neutral_vote_or_a_lost_fact(response):
    with app() as (client, model):
        before = state(client)
        complete = model._complete

        async def repair(job):
            if "只重新評估" in job["messages"][0]["content"]:
                if response == "timeout":
                    raise asyncio.TimeoutError
                return response
            return await complete(job)

        model._complete = repair
        trace, frames, _ = ask(client, model, "我的畫筆是靛藍色。", facts=[["我", "畫筆顏色", "靛藍色", "add", ""]],
                               update={"appraisal": [5, 3, True, 1, 8, 5, 0, 3]})
        assert trace["affect_unavailable"] and not trace["error"]
        assert trace["fact_results"] == ["ADD"] and frames[-1]["provider"].startswith("chat:")
        assert state(client)["relationship"] == before["relationship"]
        assert state(client)["affect"] == before["affect"]
        assert not any(m.get("perspective") for m in memories(client))


@pytest.mark.parametrize("failure", ["malformed", "timeout", "truncated", "injected"])
def test_failed_supplement_preserves_reviewed_decision_and_speech(failure):
    with app() as (client, model):
        complete = model._complete

        async def repair(job):
            if job["messages"][0]["content"].endswith(reading_recovery.FACTS_ONLY):
                if failure == "timeout":
                    raise asyncio.TimeoutError
                if failure == "truncated":
                    raise ValueError("bad stream")
                if failure == "injected":
                    return json.dumps(dict(who="self", confidence=.99, new_facts=[],
                                           action="lamp_on", reliability=-9, event="betrayal"))
                return '{"new_facts":'
            return await complete(job)

        model._complete = repair
        trace, frames, _ = ask(client, model, "我的筆袋是橘色。", facts=[
            ["我", "筆袋顏色", "橘色", "add", ""], ["broken"]])
        assert trace["coverage_failure"] and not trace["error"]
        assert trace["fact_results"] == ["ADD"] and not frames[-1]["actions"]
        assert frames[-1]["provider"].startswith("chat:") and trace["story_event"] != "betrayal"


def test_affect_repair_cannot_grant_actions_or_authorize_new_events():
    with pytest.raises(ValueError):
        reading_recovery.merge_affect("{}", '{"action":"lamp_on","event":"promise"}', {})


def test_missing_identity_cannot_be_salvaged_as_an_observation():
    with pytest.raises(ValueError):
        episodes.decode('{"facts":[],"appraisal":null}', {}, without_affect=True)
