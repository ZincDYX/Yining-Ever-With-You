"""A request to act may share a sentence with a perfectly answerable question."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_continuity_runtime import performance
from test_episodes import app, ask
from yining_agent import adjudication, episode_flow, grounded, grounded_review


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")


@pytest.mark.parametrize("words", [
    "你還記得我選了什麼嗎？麻煩指給我。",
    "來看看那幅星圖吧。",
    "幫我把風扇關掉。",
    "請看這個。",
])
def test_possible_requests_include_dynamic_props(words):
    assert grounded_review.scene_candidate(dict(player=words, objects={"art": "星图", "fan": "风扇"}))


def test_confirmed_mixed_request_transfers_before_any_speech_or_writes(monkeypatch):
    judge = object()
    actor = dict(player="你記得我挑的哪個嗎？指一指吧。", memory={"private": "old"}, objects={})
    model = SimpleNamespace(reviewer=judge)
    exchange = SimpleNamespace(trace={}, core=SimpleNamespace(provider=model), book=None,
                               actor=actor, continuous=True, retry=False)

    async def vote(provider, prompt, view, limit, **kwargs):
        assert provider is judge and kwargs["schema"] is grounded_review.SceneRequest
        assert view["player"] == actor["player"] and "memory" not in view
        return '{"in_room":true}'

    monkeypatch.setattr(grounded_review, "request", vote)
    assert asyncio.run(grounded.Exchange.run(exchange, None)) is None
    assert exchange.trace["scene_requested"] is True


@pytest.mark.parametrize("result", [False, "true", None])
def test_non_request_and_classifier_failure_keep_speech_and_do_not_execute(monkeypatch, result):
    requests = []
    original = grounded_review.request

    async def judge(model, prompt, view, limit, **kwargs):
        if kwargs["schema"] is not grounded_review.SceneRequest:
            return await original(model, prompt, view, limit, **kwargs)
        requests.append(view)
        if result is None:
            raise asyncio.TimeoutError
        return json.dumps({"in_room": result})

    monkeypatch.setattr(grounded_review, "request", judge)
    with app() as (client, model), performance(model, "嗯，慢慢來。") as calls:
        text = "先別指給我，我想自己猜。"
        trace, frames, _ = ask(client, model, text)
        assert [r["player"] for r in requests] == [text]
        assert not trace["error"] and trace["review_path"] == "continuity"
        assert not frames[-1]["actions"] and frames[-1]["speech_before"] == "嗯，慢慢來。"
        assert sum(n == "ContinuousTurn" for n, _ in calls) == 1


def test_normal_chat_does_not_wait_for_a_routing_vote(monkeypatch):
    async def unexpected(*args, **kwargs):
        pytest.fail("ordinary chat should need no scene request")

    monkeypatch.setattr(grounded_review, "confirm_scene", unexpected)
    with app() as (client, model), performance(model, "那你先坐會兒。"):
        trace, frames, _ = ask(client, model, "剛下班，累壞了。")
        assert not trace["error"] and not frames[-1]["actions"]


@pytest.mark.parametrize("change,verified,calls", [
    ({}, True, 1), ({"presentation": "voice"}, False, 0), ({"source": None}, False, 0),
    ({"owner": "character"}, False, 0), ({"action_authorized": False}, False, 0),
    ({"action_check": "conflicting_reference"}, False, 0), ({"gesture_confirmed": False}, False, 0),
    ({"preference_request": "decline"}, False, 0), ({"period": "former"}, False, 0),
    ({"scene_requested": False}, False, 0), ({"quote": "指一指"}, False, 1),
    ({"voter_owner": "other"}, False, 1), ({"immediate": False}, False, 1),
    ({"intent": "recall"}, False, 1), ({"timeout": True}, False, 1),
])
def test_only_an_independent_full_display_request_can_fill_an_omission(monkeypatch, change, verified, calls):
    change = change.copy()
    text = "按我平常的口味，能指一指適合我的嗎？"
    source = SimpleNamespace(owner=change.pop("owner", "player"), disclosures=[],
                             presentation=change.pop("presentation", "unspecified"))
    req = SimpleNamespace(input=SimpleNamespace(text=text, source="text"))
    read = SimpleNamespace(action="recommend", period=change.pop("period", "current"), facts=[], event="none")
    action = SimpleNamespace(type="point_at")
    observed = []

    async def inspect(judge, message, view, schema, trace, timer):
        observed.append(view)
        assert message == adjudication.DISPLAY
        if change.get("timeout"):
            raise asyncio.TimeoutError
        return schema(owner=change.get("voter_owner", "player"), intent=change.get("intent", "choose"),
                      immediate=change.get("immediate", True), quote=change.get("quote", text))

    monkeypatch.setattr(episode_flow, "audit", inspect)
    trace = dict(scene_requested=True, action_check="cited", preference_request="choose", action_authorized=True)
    trace.update({k: v for k, v in change.items() if k in trace or k == "gesture_confirmed"})
    for _ in range(2):
        assert asyncio.run(episode_flow.display_permitted(
            None, req, read, change.get("source", source), action, trace)) is verified
    assert observed == [{"player": text}] * calls
