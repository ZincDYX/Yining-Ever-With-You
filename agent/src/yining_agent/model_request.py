"""Bound one model task across transport retries and schema correction."""
import asyncio
import os
from time import perf_counter, time

import httpx

from . import live, reactions, timing
from .provider_capacity import Admission, RateLimited, ServiceUnavailable, capacity, is_overloaded, retry_delay
from .providers import GenerationLimit
from .review_stream import ReviewStream, finish
from .structured_output import response_format
from .voice_priority import DEFERRABLE


def _retry_delay(value):
    return retry_delay(value, clock=time)


def rate_limited(model):
    return model is not None and capacity(model).limited(perf_counter())


async def admit_foreground(model, judge, trace):
    """Wait once for a prior turn's brief cooldown, before starting any calls.

    Run inside the existing turn deadline and timing context. Never reset the
    turn origin: a new refusal during the wait must also bar sibling stages.
    """
    entered = perf_counter()
    started = timing.turn_started()
    if started is None:
        started = entered
    endpoints = {capacity(endpoint) for endpoint in (model, judge) if endpoint is not None}

    def available_at():
        ready, refusal = entered, RateLimited
        for endpoint in endpoints:
            gate = endpoint.gate
            if gate is None:
                continue
            received, until = gate
            if received >= started:
                raise endpoint.refusal()
            if until > ready:
                ready, refusal = until, endpoint.refusal
        return ready, refusal

    ready, refusal = available_at()
    if ready <= entered:
        return
    budget_ms = trace.get("budget_ms")
    if ready > entered + 3.2 or (budget_ms is not None and ready >= started + budget_ms / 1000):
        raise refusal()
    # An event loop timer may fire up to one clock tick early. Wait for the
    # original absolute deadline only. Never extend it for a new refusal.
    now = entered
    while now < ready:
        await asyncio.sleep(max(ready - now, .001))
        now = perf_counter()
        trace["admission_wait_ms"] = round((now - entered) * 1000, 2)
        updated, cause = available_at()
        if updated > ready:
            raise cause()
        if budget_ms is not None and now >= started + budget_ms / 1000:
            raise refusal()


class RequestBudget:
    """Owned by a single logical read or audit, never shared across sibling tasks."""

    def __init__(self, model, attempts=2):
        self.seconds = min(10., getattr(model, "budget", 10.))
        self.deadline = perf_counter() + self.seconds
        self.max_attempts = attempts
        self.remaining = attempts

    @property
    def available(self):
        return self.remaining > 0 and perf_counter() < self.deadline

    def take(self):
        if not self.available:
            raise asyncio.TimeoutError
        self.remaining -= 1


async def _progressive(review, pieces, seconds, *, max_gap=2.5):
    """Watch silence, not elapsed generation. Keep a single task for the SSE stream."""
    last = perf_counter()
    first = asyncio.get_running_loop().create_future()

    async def observed():
        nonlocal last
        async for part in pieces:
            if part:
                last = perf_counter()
                if not first.done():
                    first.set_result(None)
            yield part

    task = asyncio.create_task(review.consume(observed()))
    try:
        # A quiet queue is not a broken connection. Keep the original
        # request until the shared deadline, even when other stages have
        # already completed. Real transport failures still surface via task.
        done, _ = await asyncio.wait((task, first), timeout=seconds,
                                     return_when=asyncio.FIRST_COMPLETED)
        if not done:
            raise asyncio.TimeoutError
        silence = min(max_gap, seconds * .55)
        while not task.done():
            remaining = last + silence - perf_counter()
            if remaining <= 0:
                raise asyncio.TimeoutError
            await asyncio.wait((task,), timeout=remaining)
        return task.result()
    finally:
        first.cancel()
        await finish(task)


_BROKEN = (BrokenPipeError, ConnectionResetError, httpx.NetworkError, httpx.RemoteProtocolError)


async def request(model, instruction, packet, limit, review=None, *, retry_trace=None, stage="", window=None,
                  schema=None, on_content=None, buffered_retry=False):
    job = live.payload(model, instruction, packet, limit)
    job["response_format"] = response_format(model, schema)
    # Relays may default to high sampling even for attribution votes. Keep some
    # variation for spoken dialogue, but use greedy decoding for factual checks.
    if (schema and job["response_format"]["type"] == "json_schema"
            and model.model.lower().rsplit("/", 1)[-1].startswith("deepseek-")
            and not job.get("reasoning_effort")):
        job["temperature"] = getattr(schema, "speech_temperature", .4) if stage == "response" else 0
    window = window or RequestBudget(model)
    admission = Admission(model)
    content_started = False

    async def stream():
        nonlocal content_started
        async for piece in model.events(job):
            if on_content and not content_started and not (piece and piece.strip()):
                continue
            if on_content and piece and piece.strip():
                on_content()
            if not content_started and piece and piece.strip():
                content_started = True
                admission.received()
            yield piece

    async def send(watch):
        if review is not None:
            pieces = stream()
            if watch:
                return await _progressive(review, pieces, window.seconds)
            return await review.consume(pieces)
        stream_check = stage in {
            "speech_review", "source", "input_review", "stance_review", "coverage_review",
            "binding_review", "fact_repair", "part_repair", "relation_review", "feeling_review", "parent_review",
        } or (stage == "response" and schema is not None)
        if not buffered_retry and os.getenv("YINING_STREAM_REVIEWS", "0") == "1" and stream_check:
            # Keep the exact same job, schema, deadline and attempt budget.
            # events() validates the end marker and reports first content.
            # A valid-looking JSON prefix is never a completed verdict.
            return "".join([piece async for piece in stream()])
        # A non-streaming reviewer has no observable progress signal. A
        # mid-window cancellation just requeues the identical prompt behind
        # the first one. The outer deadline still bounds the entire review.
        return await model._complete(job)

    async def invoke(watch=False):
        nonlocal content_started
        content_started = False
        priority = admission.state.voice_priority
        if priority is not None and stage in DEFERRABLE:
            await priority.wait()
        with admission.wrapped(job):
            return await send(watch)

    async def bounded():
        window.take()
        timed_out = False
        try:
            return await invoke(retry_trace is not None and window.available)
        except (asyncio.TimeoutError, httpx.TimeoutException):
            if retry_trace is None or not window.available:
                raise
            timed_out = True
            retry_trace[stage + "_timeout_retry"] = True
        except GenerationLimit:
            if not window.available:
                raise
            job[model.limit_field] = min(2048, max(512, 2 * limit))
        except httpx.HTTPStatusError as exc:
            if not window.available or (admission.probe is None and exc.response.status_code not in (502, 504)):
                raise
            await asyncio.sleep(.15)
        except _BROKEN:
            if not window.available:
                raise
        # Once the client has an approved line, replaying its parent stream
        # can generate a different assessment and duplicate a billable turn.
        if getattr(review, "opening", None) and reactions.published():
            raise ValueError("incomplete_response")
        window.take()
        # Before the first fragment there is no draft to revoke. Withdrawing
        # the empty opening would also start a blind audit during cooldown.
        if content_started and isinstance(review, ReviewStream):
            await review.discard_partial()
        try:
            return await invoke()
        except _BROKEN:
            # Preserve one reconnect for a half-closed pooled socket after a
            # timeout. This never creates a new validation or time budget.
            if not timed_out or getattr(review, "opening", None) and reactions.published():
                raise
            if content_started and isinstance(review, ReviewStream):
                await review.discard_partial()
            retry_trace[stage + "_reconnect"] = True
            return await invoke()

    with timing.stage(stage, retry=buffered_retry or window.remaining < window.max_attempts):
        return await asyncio.wait_for(bounded(), max(0., window.deadline - perf_counter()))
