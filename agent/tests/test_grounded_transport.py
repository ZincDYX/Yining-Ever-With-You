"""Transport failure may consume one spare vote, never a second performance."""
import asyncio
import json

import httpx
import pytest

from test_episodes import app, ask, command
from test_grounded import FACT, TEXT, script, turn
from test_verified_opening import Preview
from yining_agent import grounded_review, review_transport


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "grounded")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "1")
    monkeypatch.setattr(review_transport, "IDLE_SECONDS", .04)


def wire(model, drafts, checks, stalled):
    model.loopback = False
    log = script(model, drafts, checks)
    complete, generate = model._complete, model.events
    primary, spare = [], []

    async def events(job):
        name = job["response_format"]["json_schema"]["name"]
        if name == "Turn":
            async for piece in generate(job):
                yield piece
        elif name in ("ImmediateReview", "Review"):
            primary.append(job)
            async for piece in stalled(job):
                yield piece
        else:
            yield await complete(job)

    async def buffered(job):
        if job["response_format"]["json_schema"]["name"] in ("Review", "ImmediateReview"):
            spare.append(job)
        return await complete(job)

    model.events, model._complete = events, buffered
    return primary, spare, log


@pytest.mark.parametrize("winner", ["first", "second", "partial"])
def test_single_author_after_long_first_token(monkeypatch, winner):
    monkeypatch.setattr(review_transport, "FIRST_TOKEN_SECONDS", .035)
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")
    with app() as (client, model):
        model.loopback = False
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        script(model, [turn("好。")], ["ok"])
        attempts, closed = [], []
        both = asyncio.Event()

        async def generate(job):
            number = len(attempts)
            attempts.append(job)
            try:
                if winner == "partial":
                    yield '{"line":'
                    await asyncio.sleep(.09)
                    yield json.dumps(turn("一起走吧。")["line"]) + "}"
                    return
                if number:
                    both.set()
                await asyncio.wait_for(both.wait(), 2)
                if (number == 1) != (winner == "second"):
                    await asyncio.Event().wait()
                yield json.dumps(dict(line=turn("一起走吧。")["line"]))
            finally:
                closed.append(number)

        model.events = generate
        trace, frames, _ = ask(client, model, "散散步？")
        assert not trace["error"] and frames[-1]["speech_before"] == "一起走吧。"
        assert len(preview.commits) == 1 and preview.started == ["一起走吧。"]
        assert sorted(closed) == ([0] if winner == "partial" else [0, 1])
        if winner != "partial":
            assert attempts[0] == attempts[1] and trace["generation_rescue"] == "idle"
        else:
            assert "generation_rescue" not in trace


@pytest.mark.parametrize("prefix", [False, True])
def test_missing_end_marker_cannot_decide_or_repeat_speech(tmp_path, prefix):
    closed = []

    async def stall(job):
        try:
            if prefix:
                yield json.dumps(dict(basis="unfounded", verdict="unsafe"))
            await asyncio.Event().wait()
        finally:
            closed.append(True)

    path = tmp_path / "voice.db"
    for day in (1, 2):
        with app(path, day=day) as (client, model):
            client.headers["X-Yining-Reaction"] = "1"
            preview = client.app.state.core.preview = Preview()
            draft = (turn("想聽你彈。", facts=[FACT]) if day == 1 else
                     turn("手風琴。", kind="memory", refs=["e0"]))
            primary, spare, log = wire(model, [draft], ["ok"], stall)
            trace, frames, _ = ask(client, model, TEXT if day == 1 else "我上次說專長是什麼？",
                                   receipt=True, day=day)
            assert not trace["error"] and trace["review_transport"] == "buffered"
            assert trace["review_rescue"] == "idle" and len(closed) == day
            assert len(spare) == 1 and primary == spare
            assert len(preview.commits) == 1 and preview.started == [draft["line"]["speech"]]
            assert frames[-1]["speech_before"] == draft["line"]["speech"]
            assert sum(name == "Turn" for name, _ in log) == 1
            if day == 1:
                assert trace["input_receipt"]["written"] == 1
                command(client, 1, "end")
            else:
                assert trace["approved_citations"] == 1


@pytest.mark.parametrize("fault", ["refusal", "bad_json", "overload", "partial", "reset"])
def test_only_transport_failure_can_trigger_a_spare(fault):
    async def respond(job):
        if fault == "reset":
            raise httpx.ReadError("dropped")
        if fault == "overload":
            httpx.Response(429, request=httpx.Request("POST", "https://example.invalid")).raise_for_status()
        if fault == "bad_json":
            yield '{"verdict":'
        elif fault == "partial":
            yield json.dumps(dict(basis="present", verdict="ok"))
            await asyncio.Event().wait()
        else:
            yield json.dumps(dict(basis="present", verdict="unsafe"))

    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        primary, spare, _ = wire(model, [turn("我想想。")], ["unsafe"], respond)
        trace, _, _ = ask(client, model, "要一起去嗎？")
        assert trace["error"] and not preview.commits and not preview.approved
        assert len(primary) == 1 and len(spare) == int(fault in ("reset", "partial"))


@pytest.mark.parametrize("outcome", ["cancel", "both_fail", "original"])
def test_cleanup_and_shared_deadline(monkeypatch, outcome):
    async def run():
        started, closed = [], []
        ready = asyncio.Event()

        async def send(*args, window, buffered_retry, **kwargs):
            started.append(window.deadline)
            try:
                if buffered_retry:
                    ready.set()
                await ready.wait()
                if outcome == "original" and not buffered_retry:
                    return "veto"
                if outcome == "both_fail":
                    raise asyncio.TimeoutError
                await asyncio.Event().wait()
            finally:
                closed.append(buffered_retry)

        monkeypatch.setattr(review_transport.model_request, "request", send)
        with app() as (_, model):
            model.loopback = False
            trace = {}
            task = asyncio.create_task(review_transport.request(model, "audit", {}, 24,
                                                                schema=grounded_review.Review, trace=trace))
            await asyncio.wait_for(ready.wait(), 2)
            if outcome == "original":
                assert await task == "veto" and trace["review_transport"] == "original"
            else:
                if outcome == "cancel":
                    task.cancel()
                with pytest.raises(asyncio.CancelledError if outcome == "cancel" else asyncio.TimeoutError):
                    await task
            assert len(started) == 2 and started[0] == started[1] and sorted(closed) == [False, True]

    asyncio.run(run())
