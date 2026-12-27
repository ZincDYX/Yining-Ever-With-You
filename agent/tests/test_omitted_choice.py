"""An absent proposal can be independently resolved; an explicit veto cannot."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_api import feedback
from test_episodes import app, ask
from test_live import body
from yining_agent import adjudication, episodes, resolution, semantic
from yining_agent.contracts import TurnRequest
from yining_agent.source_scope import SourceScope


@pytest.mark.parametrize("channel,recall,item,target,missing_first_answer", [
    ("text", True, "紅茶", "tea_black", False),
    ("asr", False, "烏龍茶", "tea_oolong", False),
    ("text", True, "烏龍茶", "tea_oolong", True),
])
def test_omitted_action_gets_only_an_execution_receipt(channel, recall, item, target, missing_first_answer):
    with app() as (client, model):
        ask(client, model, f"我一向愛喝{item}。", facts=[("我", "飲品", item, "add", "", "drink")])
        model.source_vote = dict(owner="player", owner_words="我", presentation="show")
        model.secondary = dict(action=False, preference_request="choose")
        question = "能依我的口味挑一款，指給我看嗎？"
        calls = []
        answers = []
        original = model._complete

        async def review(job):
            policy = job["messages"][0]["content"]
            if policy.startswith(episodes.BOUNDARY + adjudication.GESTURE):
                calls.append(json.loads(job["messages"][-1]["content"]))
                return json.dumps(dict(intent="choose", owner="player", immediate=True, quote=question))
            raw = await original(job)
            if policy.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                result = json.loads(raw)
                if missing_first_answer and not answers:
                    result["answers"] = []
                answers.append(result["answers"])
                return json.dumps(result)
            return raw

        model._complete = review
        trace, frames, req = ask(client, model, question, source=channel, who="self", recall=recall,
                                 refs=["e0"], action="none", verdict="unsupported", grounded="present",
                                 spoken="我已經拿去廚房了。")
        plan = frames[-1]
        assert calls == [{"player": question}]
        assert answers == ([[], ["e0"]] if missing_first_answer else [["e0"]])
        assert not trace["action_authorized"] and trace["player_choice_verified"]
        assert trace["receipt_only"] and not plan["speech_before"] and len(plan["memory_refs"]) == 1
        assert [(a["type"], a["target_id"]) for a in plan["actions"]] == [("point_at", target)]
        result = feedback(plan)
        result.update(profile_id=req["profile_id"], session_id=req["session_id"])
        receipt = client.post("/v1/actions/results", json=result).json()
        assert receipt["status"] == "succeeded" and item in receipt["speech_after"]
        assert "廚房" not in receipt["speech_after"]


@pytest.mark.parametrize("conflict", [
    {"answers": ["e9"]}, {"roles": "swapped"}, {"speech": "owner"}, {"speech": "time"},
])
def test_rewriting_cannot_remove_an_earlier_explicit_conflict(conflict):
    with app() as (client, model):
        ask(client, model, "我最愛紅茶。", facts=[("我", "飲料", "紅茶", "add", "", "drink")])
        model.source_vote = dict(owner="player", owner_words="我", presentation="show")
        model.secondary = dict(action=False, preference_request="choose")
        original = model._complete
        reviews = []

        async def review(job):
            policy = job["messages"][0]["content"]
            assert not policy.startswith(episodes.BOUNDARY + adjudication.GESTURE)
            raw = await original(job)
            if not policy.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                return raw
            vote = json.loads(raw)
            if not reviews:
                vote.update(conflict)
            reviews.append(vote)
            return json.dumps(vote)

        model._complete = review
        rejected = "我昨天就替你泡好了。"
        trace, frames, _ = ask(client, model, "幫我把最愛的那種飲品指出來。", who="question",
                               refs=["e0"], recall=True, spoken=rejected,
                               verdict="unsupported", grounded="present")
        assert len(reviews) == 2 and not trace["gesture_confirmed"]
        assert trace["error"] == "review_unsupported" and not frames[-1]["actions"]
        assert rejected not in frames[-1]["speech_before"] and not frames[-1]["memory_refs"]


def candidate():
    req = body()
    req["input"]["text"] = "按我平常的口味幫我選一杯。"
    read = episodes.Reading(who="question", event="none", recall=True, confidence=.97, facts=[],
                            select=["e0"], appraisal=None, feeling=None, reliability=None)
    review = adjudication.SpeechAudit(roles="aligned", answers=["e0"], speech="unsupported",
                                      grounded="present", request="none")
    source = SourceScope(owner="player", owner_words="我", presentation="show")
    record = SimpleNamespace(status="active", kind="preference",
                             entry=SimpleNamespace(subject_id="player", category="preference", value="紅茶"))
    scope = resolution.EvidenceScope({"e0": {}}, frozenset({"e0"}), frozenset(), False)
    return dict(req=TurnRequest.model_validate(req), read=read, review=review, source=source,
                scope=scope, book=SimpleNamespace(handles={"e0": record}), decision=semantic.Decision(),
                trace={"preference_request": "choose", "action_authorized": False})


@pytest.mark.parametrize("group,changes", [
    ("read", {"action": "recommend"}), ("read", {"action": "point_at"}),
    ("read", {"target": "tea_black"}), ("read", {"event": "promise"}),
    ("read", {"period": "former"}), ("read", {"confidence": .7}),
    ("read", {"select": ["e0", "e2"]}), ("read", {"who": "hypothetical"}),
    ("review", {"answers": ["e1"]}), ("review", {"answers": ["e0", "e1"]}),
    ("review", {"roles": "swapped"}), ("review", {"period": "history"}),
    ("review", {"execution": "point_at@tea_oolong"}), ("review", {"speech": "owner"}),
    ("source", {"owner": "other"}), ("source", {"presentation": "voice"}),
    ("source", {"presentation": "unspecified"}), ("trace", {"preference_request": "decline"}),
    ("trace", {"preference_request": "recall"}), ("trace", {"ignored_optional": "action"}),
    ("trace", {"gesture_confirmed": False}), ("trace", {"incomplete_input": True}),
    ("entry", {"subject_id": "peer"}), ("entry", {"category": "fact"}),
    ("record", {"status": "superseded"}), ("record", {"status": "retracted"}),
    ("input", {"text": "假設我請你幫我挑一杯呢？"}), ("input", {"source": "ambient"}),
    ("prop", {"visible": False}), ("prop", {"state": "held"}),
])
def test_ambiguity_prior_veto_or_unavailable_prop_cannot_be_reconsidered(group, changes):
    params = candidate()
    record = params["book"].handles["e0"]
    targets = {**params, "record": record, "entry": record.entry, "input": params["req"].input,
               "prop": next(o for o in params["req"].world.objects if o.id == "tea_black")}
    if group == "trace":
        params["trace"].update(changes)
    else:
        for key, value in changes.items():
            setattr(targets[group], key, value)

    async def unexpected(_):
        pytest.fail("Must not re-ask for permission on an ineligible request")

    assert asyncio.run(resolution.omitted_choice(**params, confirm=unexpected)) is None


@pytest.mark.parametrize("override", [
    None, {"owner": "other"}, {"owner": "unclear"}, {"quote": "幫我選一杯"},
    {"immediate": False}, {"intent": "recall"}, {"intent": "other"},
])
def test_denied_blind_confirmation_cannot_be_retried_by_rewording(override):
    params = candidate()
    calls = []

    async def deny(text):
        calls.append(text)
        if override is not None:
            values = dict(owner="player", quote=text, immediate=True, intent="choose")
            return adjudication.GestureRequest(**{**values, **override})

    for _ in range(2):
        assert asyncio.run(resolution.omitted_choice(**params, confirm=deny)) is None
    assert calls == [params["req"].input.text]
    assert params["trace"]["gesture_confirmed"] is False
    assert not params["decision"].action
