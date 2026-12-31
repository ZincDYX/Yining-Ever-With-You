"""Action latency must not buy authority, invented evidence or canned speech."""
import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from test_api import feedback
from test_episodes import app, ask
from test_live import body
from yining_agent import grounded_review, scene_delivery as scene
from yining_agent.contracts import TurnRequest


@pytest.mark.parametrize("words,expected", [
    ("請朝窗台那盆薄荷點點頭。", True),
    ("你把臉側向那盞壁燈吧。", True),
    ("幫我挪一下薄荷。", True),
    ("那盆薄荷是奶奶送我的。", False),
    ("請你猜猜我剛剛遇到了誰。", False),
    ("你先聽聽這個故事。", False),
])
def test_request_form_only_nominates_real_scene_references(words, expected):
    actor = dict(player=words, objects={"pot": "薄荷", "sconce": "壁燈"})
    assert grounded_review.scene_candidate(actor) is expected


def example():
    data = body()
    data["input"]["text"] = "可以指一下紅茶嗎？"
    req = TurnRequest.model_validate(data)
    view = dict(player=req.input.text, pointing=None, preferences={},
                objects={o.id: dict(name=o.name, active=o.active, actions=o.actions) for o in req.world.objects})
    target = dict(choice="point_at")
    order = scene.Order(**target, quote=req.input.text, immediate=True, sole_request=True)
    reply = scene.Reply(**target, speech="紅茶呀，你想喝一口嗎？", face="happy", tone="fond")
    return req, view, order, reply


@pytest.mark.parametrize("change", [
    {"choice": "other"}, {"quote": "指一下紅茶"}, {"immediate": False},
    {"sole_request": False}, {"choice": "inspect"}, {"choice": "preference_1"},
])
def test_independent_reader_must_match_entire_request(change):
    req, view, order, reply = example()
    assert scene.resolve(req, view, order, reply)[0].target_id == "tea_black"
    assert scene.resolve(req, view, order.model_copy(update=change), reply) is None


@pytest.mark.parametrize("conflict", ["hidden", "permission", "target", "ambiguous", "inactive"])
def test_both_models_agreeing_cannot_override_the_world(conflict):
    req, view, order, reply = example()
    obj = next(o for o in req.world.objects if o.id == "tea_black")
    if conflict == "hidden":
        obj.visible = False
    elif conflict == "permission":
        req.world.capabilities.remove("point_at")
    elif conflict == "target":
        req.input.text = order.quote = "指給我看吧。"
    elif conflict == "ambiguous":
        req.input.text = order.quote = "紅茶跟烏龍茶都指給我。"
    else:
        req.input.text = order.quote = "關掉檯燈。"
        order.choice = reply.choice = "power_off"
    assert scene.resolve(req, view, order, reply) is None


def test_a_preference_needs_a_matching_live_record_and_spoken_value():
    req, view, order, reply = example()
    order.choice = reply.choice = "preference_0"
    req.input.text = order.quote = "請指給我看我最常喝的飲料。"
    assert scene.resolve(req, view, order, reply) is None
    view["preferences"]["e1"] = dict(target="water", name="水")
    assert scene.resolve(req, view, order, reply) is None
    view["preferences"]["e1"] = dict(target="tea_black", name="紅茶")
    intent, ref = scene.resolve(req, view, order, reply)
    assert ref == "e1" and intent.target_id == "tea_black"
    reply.speech = "你喜歡的是烏龍茶。"
    assert scene.resolve(req, view, order, reply) is None


@pytest.mark.parametrize("status", ["succeeded", "failed"])
def test_verified_action_uses_parallel_readers_and_unmodified_actor_speech(monkeypatch, status):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")
    req, _, order, reply = example()
    calls = []
    ready = asyncio.Event()

    async def confirm(*args, **kwargs):
        return json.dumps(dict(in_room=True))

    async def respond(model, instruction, payload, limit, *, schema, **kwargs):
        calls.append(schema)
        if schema is scene.Order:
            assert "speech" not in payload and "recent" not in payload
            ready.set()
            return order.model_dump_json()
        if schema is scene.Reply:
            await asyncio.wait_for(ready.wait(), 1)
            return reply.model_dump_json()
        assert schema is scene.Approval and payload["speech"] == reply.speech
        return '{"verdict":"ok"}'

    monkeypatch.setattr(grounded_review, "request", confirm)
    monkeypatch.setattr(scene, "request", respond)
    with app() as (client, model):
        model.live_format = "json_schema"
        trace, frames, body_sent = ask(client, model, req.input.text)
        plan = frames[-1]
        assert not plan["speech_before"]
        result = feedback(plan, status=status)
        result.update(profile_id=body_sent["profile_id"], session_id=body_sent["session_id"])
        response = client.post("/v1/actions/results", json=result).json()
        assert response["status"] == status
        assert (response["speech_after"] == reply.speech) == (status == "succeeded")
        assert client.post("/v1/actions/results", json=result).json() == response
    assert not trace["error"] and trace["action_path"] == "direct"
    assert [s["target_id"] for s in frames[-1]["actions"]] == ["tea_black"]
    assert len(calls) == 3


def test_success_line_is_bound_to_actual_state_and_current_turn():
    event = NS(action="toggle", target_id="lamp_01", active=True)
    trace = dict(action_path="direct", receipt_only=True, action_authorized=True,
                 action_reply=dict(text="這樣看得清楚一點嗎？", target="lamp_01", verb="toggle", active=True))
    assert scene.result_line(trace, event) == trace["action_reply"]["text"]
    assert not scene.result_line(dict(trace, error="expired_evidence"), event)
    assert not scene.result_line(dict(trace, action_path="full"), event)
    assert not scene.result_line({}, event)
    event.active = False
    assert not scene.result_line(trace, event)


@pytest.mark.parametrize("verdict", ["empty", "premature", "unsupported", "mismatch", "mixed"])
def test_unapproved_text_and_intent_are_not_delivered(monkeypatch, verdict):
    req, view, order, reply = example()
    core = NS(provider=NS(reviewer=None), preview=None)
    actor = dict(character=dict(voice=""), state={}, recent=[])
    book = NS(handles={}, evidence={})

    async def respond(model, prompt, payload, limit, *, schema, **kwargs):
        if schema is scene.Approval:
            return json.dumps(dict(verdict=verdict))
        return (order if schema is scene.Order else reply).model_dump_json()

    monkeypatch.setattr(scene, "request", respond)
    trace = {}
    assert asyncio.run(scene._propose(core, req, view, actor, book, trace)) is None
    assert trace["action_reason"] == verdict and "action_authorized" not in trace
