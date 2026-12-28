"""Observe HTTP cost without storing model data or changing request execution."""
import asyncio
import json

import httpx
import pytest

from test_semantic import frame, machine
from yining_agent import episode_flow, timing
from yining_agent.providers import ChatProvider
from yining_agent.review_stream import ReviewStream
from yining_agent.semantic import Verdict


def test_turn_trace_records_classic_phases_without_recounting_replay(machine):
    client, play, _ = machine
    result = play("只在輸入中可見", frame())
    response = client.get("/v1/trace/" + result["turn_id"], params={"profile_id": "fixture"})
    trace = response.json()
    assert trace["state_update_ms"] >= 0
    costs = trace["model_calls"]
    assert set(costs) == {"interpretation", "response", "speech_review"}
    for row in costs.values():
        assert row["calls"] == 1 and row["retries"] == row["failed"] == 0
        assert row["total_ms"] >= 0 and "first_content_ms" not in row
        assert 0 <= row["start_ms"] <= row["end_ms"] <= trace["elapsed_ms"]
    assert "fictional" not in json.dumps(costs)


def test_public_stream_timing_excludes_hidden_data_and_single_json_fallback():
    def send(request):
        if json.loads(request.content)["stream_case"]:
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=(
                'data: {"choices":[{"delta":{"reasoning_content":"not a public chunk"}}]}\n'
                'data: {"choices":[{"delta":{"content":"reply"},"finish_reason":"stop"}]}\n'))
        return httpx.Response(200, json={"choices": [{"message": {"content": "reply"}}]})

    async def run():
        provider = ChatProvider("https://model.invalid/v1", "test", output="live")
        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as provider._pool:
            trace = {}
            with timing.collect(trace):
                for stream, name in ((True, "response"), (False, "private-input")):
                    with timing.stage(name):
                        assert [part async for part in provider.events(dict(stream_case=stream))] == ["reply"]
            return trace["model_calls"]

    costs = asyncio.run(run())
    assert set(costs) == {"response", "auxiliary"}
    assert 0 <= costs["response"]["first_content_ms"] <= costs["response"]["total_ms"]
    assert "first_content_ms" not in costs["auxiliary"]
    assert all(row.keys() <= timing.FIELDS and all(type(n) in (int, float) for n in row.values())
               for row in costs.values())


def test_early_review_does_not_inherit_draft_retry_count():
    def send(request):
        if not json.loads(request.content).get("stream"):
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
        delta = {"delta": {"content": '{"event":"none","extra":1}'}, "finish_reason": "stop"}
        wire = "data: " + json.dumps({"choices": [delta]}) + "\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=wire)

    async def run():
        provider = ChatProvider("https://model.invalid/v1", "test", output="live")
        trace = {}

        async def audit(view):
            return await episode_flow.request(provider, "review", view, 32, stage="input_review")

        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as provider._pool:
            with timing.collect(trace):
                async with ReviewStream({"event"}, audit) as stream:
                    await episode_flow.request(provider, "draft", {}, 64, stream,
                                               retry_trace=trace, stage="interpretation")
                    assert await stream.task == "ok"
        return trace["model_calls"]

    costs = asyncio.run(run())
    assert set(costs) == {"interpretation", "input_review"}
    assert all(row["calls"] == 1 and not row["retries"] for row in costs.values())
    assert "first_content_ms" in costs["interpretation"] and "first_content_ms" not in costs["input_review"]


def test_parallel_turns_and_reviews_count_only_retried_transports():
    async def review(stage, retry):
        with timing.stage(stage):
            if retry:
                with pytest.raises(httpx.ReadTimeout), timing.attempt():
                    await asyncio.sleep(0)
                    raise httpx.ReadTimeout("sensitive endpoint")
            with timing.attempt():
                await asyncio.sleep(0)

    async def turn(stage):
        trace = {}
        with timing.collect(trace):
            await asyncio.gather(review(stage, False), review(stage, True))
        return trace["model_calls"]

    async def run():
        return await asyncio.gather(turn("input_review"), turn("speech_review"))

    results = asyncio.run(run())
    for stage, costs in zip(("input_review", "speech_review"), results):
        assert set(costs) == {stage}
        assert costs[stage]["calls"] == 3
        assert costs[stage]["timeouts"] == costs[stage]["failed"] == costs[stage]["retries"] == 1
        assert "endpoint" not in json.dumps(costs)


def test_transport_status_counters_do_not_retain_headers_or_urls():
    trace = {}
    with timing.collect(trace), timing.stage("source"):
        for code in (429, 502, 503, 504):
            with pytest.raises(httpx.HTTPStatusError), timing.attempt():
                req = httpx.Request("POST", "https://private.invalid/", headers={"Authorization": "dummy"})
                httpx.Response(code, request=req).raise_for_status()
    row = trace["model_calls"]["source"]
    assert row["calls"] == row["failed"] == 4
    assert row["rate_limited"] == 1 and row["gateway_errors"] == 3
    assert "private" not in json.dumps(trace) and "dummy" not in json.dumps(trace)


@pytest.mark.parametrize("cause", ["schema", "timeout"])
def test_retry_counts_real_http_attempts_under_the_shared_audit_budget(cause):
    attempts = 0

    def send(request):
        nonlocal attempts
        attempts += 1
        if attempts == 1 and cause == "timeout":
            raise httpx.ReadTimeout("untrusted error")
        result = "{}" if attempts == 1 else '{"verdict":"ok"}'
        return httpx.Response(200, json={"choices": [{"message": {"content": result}}]})

    async def run():
        provider = ChatProvider("https://model.invalid/v1", "test", output="live")
        trace = {}
        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as provider._pool:
            with timing.collect(trace):
                if cause == "schema":
                    verdict = await episode_flow.audit(provider, "check", {}, Verdict, trace, "speech_review_ms")
                    assert trace["invalid_judgment"] and verdict.verdict == "ok"
                else:
                    await episode_flow.request(provider, "check", {}, 64, retry_trace=trace, stage="speech_review")
                    assert trace["speech_review_timeout_retry"]
        return trace["model_calls"]["speech_review"]

    row = asyncio.run(run())
    assert row["calls"] == attempts == 2
    assert row["retries"] == 1
    assert row["timeouts"] == row["failed"] == int(cause == "timeout")


def test_cancel_is_propagated_and_finished_trace_cannot_be_mutated():
    async def run():
        trace = {}
        started = asyncio.Event()

        async def review():
            with timing.attempt():
                started.set()
                await asyncio.Future()

        async def late():
            with timing.attempt():
                pass

        with timing.collect(trace), timing.stage("binding_review"):
            task = asyncio.create_task(review())
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            delayed = asyncio.create_task(late())
        await delayed
        with timing.attempt():
            pass
        return trace["model_calls"]["binding_review"]

    row = asyncio.run(run())
    assert row["calls"] == row["cancelled"] == 1
    assert row["failed"] == row["timeouts"] == 0
