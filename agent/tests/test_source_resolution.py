"""Regressions for independent role, source and gesture votes."""
import json
from types import SimpleNamespace

import pytest

from test_episodes import app, ask
from yining_agent import adjudication, episodes, perspective, resolution


@pytest.mark.parametrize("permission", ["character", "recall"])
@pytest.mark.parametrize("owner,quote_ok,action,allow", [
    ("player", True, "choose", True),
    ("player", False, "choose", False),
    ("player", True, "recall", False),
    ("yining", True, "choose", False),
    ("other", True, "choose", False),
    ("unclear", True, "choose", False),
])
def test_disputed_subject_needs_direct_independent_selection(permission, owner, quote_ok, action, allow):
    text = "我一向愛喝哪一款？指給我看吧。"
    with app() as (client, model):
        model.source_vote = dict(owner="player", owner_words="我", presentation="show")
        ask(client, model, "我最愛紅茶。", facts=[("我", "飲料", "紅茶", "add", "", "drink")])
        model.secondary = dict(action=False, preference_request=permission)
        original = model._complete

        async def judge(job):
            system = job["messages"][0]["content"]
            if system.startswith(episodes.BOUNDARY + adjudication.GESTURE):
                assert json.loads(job["messages"][-1]["content"]) == {"player": text}
                return json.dumps(dict(intent=action, owner=owner, immediate=True,
                                       quote=text if quote_ok else text[9:]))
            data = json.loads(await original(job))
            if system.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                data["request"] = "recommend"
            return json.dumps(data)

        model._complete = judge
        tr, frames, _ = ask(client, model, text, who="question", action="point_at", target="tea_black",
                            grounded="memory", spoken="你最喜歡紅茶。", recall=True, refs=["e0"])
        assert tr["player_choice_verified"] is allow
        assert [a["target_id"] for a in frames[-1]["actions"]] == (["tea_black"] if allow else [])


@pytest.mark.parametrize("changes,ok", [
    ({}, True),
    ({"scene_id": "other"}, False),
    ({"scene_span": "這個是我大學做的"}, False),
    ({"scene_span": "做的"}, False),
    ({"request": "recommend"}, False),
    ({"roles": "swapped"}, False),
    ({"answers": ["e0"]}, False),
    ({"grounded": "unsupported"}, False),
    ({"speech": "missing"}, False),
])
def test_authored_story_needs_exact_accessible_evidence(changes, ok):
    fields = dict(answers=[], speech="ok", roles="aligned", grounded="present",
                  scene_id="decoration", scene_span="這是我中學做的")
    review = adjudication.SpeechAudit.model_validate({**fields, **changes})
    scope = resolution.EvidenceScope({}, frozenset(), frozenset(), False)
    line = SimpleNamespace(task="", refs=[])
    read = SimpleNamespace(who="question", action="none")
    prop = dict(id="decoration", background="桌上的小東西", canon="這是我中學做的紙花。")
    assert resolution.authored_answer({"objects": [prop]}, read, review, line, scope) == ok
    prop.pop("canon")
    assert not resolution.authored_answer({"objects": [prop]}, read, review, line, scope)


def test_disclosure_repair_keeps_last_turn_without_reusing_unrelated_evidence():
    packet = dict(scene=dict(source="asr", objects=[{"canon": "故事"}]),
                  earlier=["舊話題"], evidence=dict(e1={}), state=dict(trust=.3))
    perspective.focus_disclosure(packet, ["過去", "剛才"])
    assert packet["recent"] == ["剛才"] and packet["state"]["trust"] == .3
    assert not packet["earlier"] and not packet["evidence"] and not packet["scene"]["objects"]


@pytest.mark.parametrize("action,target", [
    ("point_at", "tea_black"), ("inspect", "book_01"), ("look_at", "tea_oolong"),
])
def test_action_performer_is_preserved_even_when_the_partner_participates(action, target):
    from test_api import feedback

    with app() as (client, model):
        _, frames, req = ask(client, model, "請你幫忙。", action=action, target=target)
        result = feedback(frames[-1])
        result.update(profile_id=req["profile_id"], session_id=req["session_id"])
        assert client.post("/v1/actions/results", json=result).json()["status"] == "succeeded"
        ask(client, model, "剛才是誰做的？", who="question")
        record = next(r for r in model.packet["evidence"].values() if r.get("action") == action)
        assert record["actor"] == "yining" and record["shared"]
        assert model.review_input["prior_outcomes"][-1]["actor"] == "yining"
        rendered = next(r for r in model.actor_input["evidence"].values() if r.get("action") == action)
        assert rendered["actor"] == "以寧" and "在場" in rendered["basis"]


def test_both_people_can_refer_to_the_same_prop_without_swapping_performers():
    shared = {"target": "book_01", "action": "inspect", "actor": "yining", "shared": True}
    sensor = {"target": "book_01", "player_action": "gaze", "actor": "player"}
    results = perspective.views({"e0": shared, "e1": sensor})
    assert [r["actor"] for r in results.values()] == ["以寧", "玩家"]
    assert shared["actor"] == "yining" and sensor["actor"] == "player"


@pytest.mark.parametrize("permission", ["decline", "recall"])
def test_recall_alone_or_a_veto_never_gives_permission_to_point(permission):
    with app() as (client, model):
        ask(client, model, "我喜歡紅茶。", facts=[("我", "飲料", "紅茶", "add", "", "drink")])
        model.secondary = dict(action=True, preference_request=permission)
        text = "我平常愛喝什麼？" if permission == "recall" else "我平常愛喝什麼？不用拿給我看。"
        _, frames, _ = ask(client, model, text, who="question", action="point_at", target="tea_black",
                           grounded="memory", spoken="紅茶。", recall=True, refs=["e0"])
        assert not frames[-1]["actions"]


@pytest.mark.parametrize("text,permission,authorized,point", [
    ("请指一下红茶。", "unknown", True, True),
    ("請指一下紅茶。", "unknown", True, True),
    ("指一下我最愛的飲料。", "unknown", True, False),
    ("指一下紅茶還是烏龍茶呢？", "unknown", True, False),
    ("不要指紅茶。", "decline", True, False),
    ("能不能指一下紅茶？", "unknown", False, False),
])
def test_literal_pointing_never_requires_an_invented_preference(text, permission, authorized, point):
    with app() as (client, model):
        model.secondary = dict(action=authorized, preference_request=permission)
        original = model._complete
        model.stance = dict(stance="uncertain", quote="我不曉得。", answerable=False, candidate="")

        async def judge(job):
            data = json.loads(await original(job))
            if job["messages"][0]["content"].startswith(episodes.BOUNDARY + adjudication.SPEECH):
                data["request"] = "recommend"
            return json.dumps(data)

        model._complete = judge
        trace, frames, _ = ask(client, model, text, who="question", action="point_at", target="tea_black",
                               grounded="unknown", spoken="我不曉得。")
        assert bool(frames[-1]["actions"]) == point
        if point:
            assert trace["receipt_only"] and frames[-1]["speech_before"] == ""
            assert frames[-1]["actions"][0]["target_id"] == "tea_black"


@pytest.mark.parametrize("override,permit", [
    ({}, True), ({"target": "tea_oolong"}, False), ({"immediate": False}, False),
    ({"quote": "紅茶"}, False), ({"sole_request": False}, False), ({"unconditional": False}, False),
])
def test_direct_point_requires_agreement_on_the_full_command(override, permit):
    with app() as (client, model):
        text = "能指給我看紅茶在哪裡嗎？"
        model.named_point = {**dict(target="tea_black", quote=text, immediate=True,
                                    sole_request=True, unconditional=True), **override}
        trace, frames, _ = ask(client, model, text, who="question", action="point_at", target="tea_black",
                               approved=False, spoken="我看看。")
        assert trace["named_point_verified"] == permit
        assert bool(frames[-1]["actions"]) == permit
        if permit:
            assert frames[-1]["speech_before"] == ""
            assert frames[-1]["actions"][0]["target_id"] == "tea_black"


@pytest.mark.parametrize("owner,immediate,granted", [
    ("player", True, True), ("player", False, False), ("other", True, False)
])
def test_low_confidence_reading_needs_three_direct_request_votes(owner, immediate, granted):
    with app() as (client, model):
        model.source_vote = dict(owner="player", owner_words="我", presentation="show")
        ask(client, model, "我愛喝烏龍茶。", facts=[("我", "飲品", "烏龍茶", "add", "", "drink")])
        model.secondary = dict(action=False, preference_request="choose")
        original = model._complete
        text = "能根據我的口味，指給我看是哪一款嗎？"

        async def judge(job):
            policy = job["messages"][0]["content"]
            if policy.startswith(episodes.BOUNDARY + adjudication.GESTURE):
                return json.dumps(dict(intent="choose", quote=text, owner=owner, immediate=immediate))
            data = json.loads(await original(job))
            if policy.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                data["request"] = "recommend"
            return json.dumps(data)

        model._complete = judge
        _, frames, _ = ask(client, model, text, who="hypothetical", update={"confidence": .74},
                           grounded="memory", spoken="烏龍茶。", recall=True, refs=["e0"])
        assert bool(frames[-1]["actions"]) == granted


@pytest.mark.parametrize("action", ["point_at", "look_at"])
@pytest.mark.parametrize("speech", ["ok", "premature"])
def test_decline_veto_precedes_a_present_tense_action_even_without_memory(action, speech):
    with app() as (client, model):
        model.secondary = dict(action=True, preference_request="decline")
        tr, frames, _ = ask(client, model, "不要指那杯紅茶，也別看它。", who="self",
                            action=action, target="tea_black", recall=False, grounded="present",
                            spoken="好，我不動。", verdict=speech)
        assert not frames[-1]["actions"]
        assert not tr["action_authorized"] and not tr.get("receipt_only")


@pytest.mark.parametrize("source, permission, authorized, allow", [
    ("text", "choose", True, True),
    ("asr", "choose", True, True),
    ("text", "choose", False, False),
    ("text", "decline", True, False),
    ("text", "recall", True, False),
    ("text", "character", True, False),
    ("asr", "unknown", True, False),
])
def test_channel_is_authoritative_without_granting_sensor_testimony(source, permission, authorized, allow):
    with app() as (client, model):
        model.source_vote = dict(owner="player", owner_words="我", presentation="show")
        ask(client, model, "我最常喝烏龍茶。", facts=[("我", "飲品", "烏龍茶", "add", "", "drink")])
        model.secondary = dict(action=authorized, preference_request=permission)
        tr, frames, _ = ask(client, model, "照我的習慣選一杯給我看。", source=source, who="sensor",
                            action="recommend", grounded="memory", spoken="烏龍茶。", recall=True, refs=["e0"])
        assert not tr["fact_results"] and not tr["story_event"]
        assert bool(frames[-1]["actions"]) == allow
        if allow:
            assert frames[-1]["actions"][0]["target_id"] == "tea_oolong"
