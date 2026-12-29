"""A real transport error closes admission, without cancelling siblings or counting local refusals."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from yining_agent import deferred, model_request, timing
from yining_agent.dialogue import error_code, fallback_label
from yining_agent.providers import ChatProvider
from yining_agent.provider_capacity import capacity, foreground_only
from yining_agent.review_stream import ReviewStream


def provider():
    return ChatProvider("http://127.0.0.1/v1", "fixture", output="live")


def test_busy_status_is_consistent_without_counting_suppression_as_http():
    blocked = error_code(model_request.RateLimited("model_rate_limited"))
    assert blocked == "RateLimited"
    assert fallback_label(blocked) == fallback_label("http_429") == "fallback:http_429"
    assert fallback_label("timeout") == "fallback:timeout"


@pytest.fixture
def admission_clock(monkeypatch):
    clock = SimpleNamespace(now=100., waits=[])

    async def wait(seconds):
        clock.waits.append(seconds)
        clock.now += seconds

    monkeypatch.setattr(timing, "perf_counter", lambda: clock.now)
    monkeypatch.setattr(model_request, "perf_counter", lambda: clock.now)
    monkeypatch.setattr(asyncio, "sleep", wait)
    return clock


@pytest.mark.parametrize("shared", [True, False])
def test_foreground_waits_once_for_both_old_gates(admission_clock, shared):
    model = provider()
    judge = model if shared else provider()
    model._rate_gate = 98., 101.
    judge._rate_gate = 99., 103.2
    trace = {"budget_ms": 8000}
    with timing.collect(trace):
        asyncio.run(model_request.admit_foreground(model, judge, trace))
        assert timing.turn_started() == 100.
        assert not model_request.rate_limited(model)
        assert not model_request.rate_limited(judge)
    assert admission_clock.waits == pytest.approx([3.2])
    assert trace == {"budget_ms": 8000, "admission_wait_ms": 3200.}
    assert judge._rate_gate == (99., 103.2)


@pytest.mark.parametrize(("gate", "budget"), [
    ((99., 104.), 8000),   # Respect long Retry-After without holding the player.
    ((99., 102.), 2000),   # The remaining turn budget ends before the gate opens.
    ((100., 100.), 8000),  # Even zero Retry-After cannot reopen the current turn.
    ((100.2, 101.), 8000),
])
def test_foreground_rejects_long_or_same_turn_cooldowns(admission_clock, gate, budget):
    model, judge = provider(), provider()
    judge._rate_gate = gate
    trace = {"budget_ms": budget}
    with timing.collect(trace), pytest.raises(model_request.RateLimited):
        admission_clock.now += .5
        asyncio.run(model_request.admit_foreground(model, judge, trace))
    assert not admission_clock.waits
    assert trace == {"budget_ms": budget}


@pytest.mark.parametrize("until", [101., 102., 120.])
def test_foreground_never_starts_a_second_wait_after_another_429(admission_clock, monkeypatch, until):
    model, judge = provider(), provider()
    model._rate_gate = 99., 102.
    advance = asyncio.sleep

    async def another_limit(seconds):
        judge._rate_gate = 101., until
        await advance(seconds)

    monkeypatch.setattr(asyncio, "sleep", another_limit)
    trace = {}
    with timing.collect(trace), pytest.raises(model_request.RateLimited):
        asyncio.run(model_request.admit_foreground(model, judge, trace))
    assert admission_clock.waits == [2.]
    assert trace == {"admission_wait_ms": 2000.}


def test_cancelled_admission_leaves_no_requests_or_gate_mutations():
    async def run():
        model = provider()
        now = timing.perf_counter()
        original = model._rate_gate = (now - 1., now + 2.)
        trace = {}
        with timing.collect(trace):
            waiting = asyncio.create_task(model_request.admit_foreground(model, None, trace))
            await asyncio.sleep(0)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
        assert not trace and model._rate_gate == original

    asyncio.run(run())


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


def test_early_timer_wake_waits_out_only_the_original_remainder(admission_clock, monkeypatch):
    model = provider()
    model._rate_gate = 99., 102.
    advance = asyncio.sleep

    async def early(seconds):
        await advance(seconds - .006 if not admission_clock.waits else seconds)

    monkeypatch.setattr(asyncio, "sleep", early)
    trace = {"budget_ms": 5000}
    with timing.collect(trace):
        asyncio.run(model_request.admit_foreground(model, None, trace))
        assert not model_request.rate_limited(model)
    assert admission_clock.waits == pytest.approx([1.994, .006])
    assert trace["admission_wait_ms"] == 2000.


def test_late_timer_cannot_resurrect_expired_turn(admission_clock, monkeypatch):
    model = provider()
    model._rate_gate = 99., 101.
    advance = asyncio.sleep

    async def late(seconds):
        await advance(seconds + 1.)

    monkeypatch.setattr(asyncio, "sleep", late)
    trace = {"budget_ms": 1500}
    with timing.collect(trace), pytest.raises(model_request.RateLimited):
        asyncio.run(model_request.admit_foreground(model, None, trace))
    assert admission_clock.waits == [2.]
    assert trace["admission_wait_ms"] == 2000.


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize(("code", "refusal"), [
    (429, model_request.RateLimited), (503, model_request.ServiceUnavailable),
])
def test_provider_and_wrapped_requests_share_refusals(direct, code, refusal):
    async def run():
        judge = provider()
        model = ChatProvider(judge.url, "writer", output="live", reviewer=judge)
        calls = []

        def send(req):
            calls.append(1)
            return httpx.Response(code, headers={"Retry-After": "60"}, text="private")

        trace = {}
        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
            model._pool = judge._pool = client
            with timing.collect(trace):
                with pytest.raises(httpx.HTTPStatusError) as failure:
                    if direct:
                        await judge._complete({})
                    else:
                        await model_request.request(model, "x", {}, 32, ReviewStream((), None),
                                                    stage="response", retry_trace={})
                assert model_request.is_overloaded(failure.value)
                with pytest.raises(refusal) as blocked:
                    await model_request.request(model, "y", {}, 32, stage="speech_review")
                assert model_request.is_overloaded(blocked.value)
                with pytest.raises(refusal):
                    await judge._complete({})
                with pytest.raises(refusal):
                    [part async for part in judge.events({})]
                assert timing.request_count() == len(calls) == 1
            with timing.collect({}), pytest.raises(refusal):
                await model_request.admit_foreground(model, judge, {})
            assert not await deferred.recover_one(SimpleNamespace(provider=model, review_enabled=True))
            assert not model_request.rate_limited(provider())
        assert "private" not in json.dumps(trace)

    asyncio.run(run())


@pytest.mark.parametrize("probe_ok", [True, False])
def test_parallel_unavailable_calls_share_one_probe_and_keep_inflight_results(probe_ok):
    async def run():
        model = provider()
        barrier = asyncio.Event()
        release = asyncio.Event()
        calls = []

        async def send(req):
            calls.append(1)
            index = len(calls)
            if index == 5:
                barrier.set()
            await barrier.wait()
            if index <= 2:
                await release.wait()
            if 2 <= index <= 5 or (index > 5 and not probe_ok):
                return httpx.Response(503)
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

        trace = {}
        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as model._pool:
            with timing.collect(trace):
                tasks = [asyncio.create_task(model_request.request(model, "x", {}, 32)) for _ in range(5)]
                results = await asyncio.gather(*tasks[2:], return_exceptions=True)
                release.set()
                assert await tasks[0] == "ok"
                # A stale 503 arriving after the probe cannot start a second one.
                with pytest.raises(httpx.HTTPStatusError):
                    await tasks[1]
                assert results.count("ok") == int(probe_ok)
                assert all(model_request.is_overloaded(r) for r in results if r != "ok")
                assert model_request.rate_limited(model) is not probe_ok
        row = trace["model_calls"]["auxiliary"]
        assert row["calls"] == len(calls) == 6
        assert row["retries"] == 1 and row["gateway_errors"] == 5 - int(probe_ok)

    asyncio.run(run())


def test_delayed_sse_consumer_rechecks_admission_before_transport():
    async def run():
        model = provider()
        calls = []

        def send(req):
            calls.append(1)
            return httpx.Response(503, headers={"Retry-After": "60"})

        class Delayed(ReviewStream):
            async def consume(self, pieces):
                with pytest.raises(httpx.HTTPStatusError):
                    await model._complete({})
                return await super().consume(pieces)

        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as model._pool:
            with timing.collect({}):
                with pytest.raises(model_request.ServiceUnavailable):
                    await model_request.request(model, "x", {}, 32, Delayed((), None), retry_trace={})
                assert len(calls) == timing.request_count() == 1

    asyncio.run(run())


@pytest.mark.parametrize("superseded", [False, True])
def test_first_probe_fragment_unblocks_direct_review_unless_newer_refusal_won(superseded):
    async def run():
        model = provider()
        gate = asyncio.Event()
        ready = asyncio.Event()
        reads = []

        async def send(req):
            if not json.loads(req.content).get("stream"):
                if superseded:
                    await gate.wait()
                    return httpx.Response(429, headers={"Retry-After": "60"})
                return httpx.Response(200, json={"choices": [{"message": {"content": "verified"}}]})
            reads.append(1)
            if len(reads) == 1:
                return httpx.Response(503)
            if superseded:
                gate.set()
                await ready.wait()
            chunk = {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                  text="data: " + json.dumps(chunk) + "\n\n")

        class Consumer(ReviewStream):
            async def consume(self, pieces):
                async for part in pieces:
                    if superseded:
                        with pytest.raises(model_request.RateLimited):
                            await model._complete({})
                    else:
                        assert await model._complete({}) == "verified"
                    assert part == "ok"
                return "complete"

        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as model._pool:
            with timing.collect({}):
                if superseded:
                    other = asyncio.create_task(model._complete({}))
                    other.add_done_callback(lambda _: ready.set())
                result = await model_request.request(model, "x", {}, 32, Consumer((), None), retry_trace={})
                assert result == "complete" and len(reads) == 2
                if superseded:
                    with pytest.raises(httpx.HTTPStatusError):
                        await other
                assert model_request.rate_limited(model) == superseded
                assert timing.request_count() == 3

    asyncio.run(run())


def test_new_server_cooldown_revokes_a_pending_probe(monkeypatch):
    async def run():
        model = provider()
        calls = []
        both = asyncio.Event()
        backing_off = asyncio.Event()
        release = asyncio.Event()

        async def send(req):
            calls.append(1)
            if len(calls) == 1:
                await both.wait()
                return httpx.Response(503)
            both.set()
            await backing_off.wait()
            return httpx.Response(429, headers={"Retry-After": "90"})

        async def pause(_):
            backing_off.set()
            await release.wait()

        monkeypatch.setattr(asyncio, "sleep", pause)
        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as model._pool:
            with timing.collect({}):
                retry = asyncio.create_task(model_request.request(model, "x", {}, 32))
                sibling = asyncio.create_task(model_request.request(model, "y", {}, 32))
                with pytest.raises(httpx.HTTPStatusError):
                    await sibling
                release.set()
                with pytest.raises(model_request.RateLimited):
                    await retry
            assert len(calls) == 2 and model._rate_gate[1] > timing.perf_counter() + 80

    asyncio.run(run())


def test_headerless_limit_reserves_recovered_capacity_for_the_player(admission_clock):
    actor, judge = provider(), provider()
    state = capacity(judge)
    state.record(httpx.Response(429), admission_clock.now, state.generation)
    admission_clock.now += 4
    assert not model_request.rate_limited(judge)
    assert foreground_only(actor, judge) and not foreground_only(actor)
    asyncio.run(model_request.admit_foreground(actor, judge, {}))
    assert not admission_clock.waits
    admission_clock.now += 56
    assert not foreground_only(actor, judge)
