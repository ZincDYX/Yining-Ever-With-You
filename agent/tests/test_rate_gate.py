"""A real transport error closes admission, without cancelling siblings or counting local refusals."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from yining_agent import deferred, model_request, timing
from yining_agent.dialogue import error_code, fallback_label
from yining_agent.providers import ChatProvider
from yining_agent.review_stream import ReviewStream


def provider():
    return ChatProvider("http://127.0.0.1/v1", "fixture", output="live")


def test_busy_status_is_consistent_without_counting_suppression_as_http():
    blocked = error_code(model_request.RateLimited("model_rate_limited"))
    assert blocked == "RateLimited"
    assert fallback_label(blocked) == fallback_label("http_429") == "fallback:http_429"
    assert fallback_label("timeout") == "fallback:timeout"


@pytest.mark.parametrize("stream", [True, False])
def test_only_first_rate_limit_hits_transport_and_expired_turn_stays_closed(stream, monkeypatch):
    now = [timing.perf_counter() + 1]
    monkeypatch.setattr(model_request, "perf_counter", lambda: now[0])
    monkeypatch.setattr(timing, "perf_counter", lambda: now[0])
    calls = []

    def send(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"}, text="sensitive error")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    async def run():
        model = provider()
        trace = {}
        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
            model._pool = client
            with timing.collect(trace):
                reader = ReviewStream((), None) if stream else None
                with pytest.raises(httpx.HTTPStatusError):
                    await model_request.request(model, "test", {}, 32, reader,
                                                stage="interpretation", retry_trace={})
                now[0] += 6
                assert model_request.rate_limited(model)
                with timing.collect({}), pytest.raises(model_request.RateLimited):
                    await model_request.request(model, "test", {}, 32, stage="source")
                now[0] += 1
                with pytest.raises(model_request.RateLimited):
                    await model_request.request(model, "test", {}, 32, stage="response")
            assert calls == [1] and list(trace["model_calls"]) == ["interpretation"]
            assert trace["model_calls"]["interpretation"]["rate_limited"] == 1
            assert "sensitive" not in json.dumps(trace)
            with timing.collect({}):
                assert await model_request.request(model, "test", {}, 32) == "ok"
            assert calls == [1, 1]

    asyncio.run(run())


def test_busy_reviewer_holds_journal_lease_before_any_db_access():
    model, reviewer = provider(), provider()
    model.reviewer = reviewer
    now = timing.perf_counter()
    reviewer._rate_gate = now, now + 60
    assert not model_request.rate_limited(model)
    assert not asyncio.run(deferred.recover_one(SimpleNamespace(provider=model, review_enabled=True)))
    model.reviewer = None
    assert not asyncio.run(deferred.recover_one(SimpleNamespace(provider=reviewer, review_enabled=True)))


def test_retry_after_fallback_and_http_date(monkeypatch):
    monkeypatch.setattr(model_request, "time", lambda: 10.)
    for value in ("", "invalid", "-1"):
        assert 0 < model_request._retry_delay(value) <= 5
    assert model_request._retry_delay("Thu, 01 Jan 1970 00:00:21 GMT") == 11
    assert model_request._retry_delay("Thu, 01 Jan 1970 00:00:05 GMT") == 0


def test_inflight_result_survives_and_longest_retry_after_wins():
    async def run():
        model = provider()
        ready = asyncio.Event()
        released = asyncio.Event()
        entered = []

        async def send(req):
            index = len(entered)
            entered.append(index)
            if len(entered) == 3:
                ready.set()
            await ready.wait()
            if index == 0:
                await released.wait()
                return httpx.Response(200, json={"choices": [{"message": {"content": "kept"}}]})
            return httpx.Response(429, headers={"Retry-After": "60" if index == 2 else "5"})

        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
            model._pool = client
            with timing.collect({}):
                tasks = [asyncio.create_task(model_request.request(model, "test", {}, 32)) for _ in range(3)]
                results = await asyncio.gather(*tasks[1:], return_exceptions=True)
                assert all(isinstance(result, httpx.HTTPStatusError) for result in results)
                released.set()
                assert await tasks[0] == "kept"
                assert model._rate_gate[1] > timing.perf_counter() + 50
                assert len(entered) == 3

    asyncio.run(run())
