"""A request to act may share a sentence with a perfectly answerable question."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_continuity_runtime import performance
from test_episodes import app, ask
from yining_agent import grounded, grounded_review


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
