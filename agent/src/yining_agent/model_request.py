"""Bound one model task across transport retries and schema correction."""
import asyncio
import os
from email.utils import parsedate_to_datetime
from time import perf_counter, time

import httpx

from . import live, reactions, timing
from .providers import GenerationLimit
from .review_stream import ReviewStream, finish
from .structured_output import response_format


class RateLimited(httpx.HTTPError):
    """Local suppression. No HTTP request was made or charged to this stage."""


def _retry_delay(value):
    """Retry-After is an integer delay or HTTP date. Never store the header."""
    value = value.strip()
    if value.isascii() and value.isdecimal() and len(value) <= 12:
        return int(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is not None:
            return max(0., date.timestamp() - time())
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return 3.


def rate_limited(model):
    gate = getattr(model, "_rate_gate", None)
    if not gate:
        return False
    received, until = gate
    started = timing.turn_started()
    # A short cooldown may expire while another stage of this turn finishes.
    # In-flight work may still succeed, but no new attempts belong to that turn.
    return perf_counter() < until or (started is not None and started <= received)


async def admit_foreground(model, judge, trace):
    """Wait once for a prior turn's brief cooldown, before starting any calls.

    Run inside the existing turn deadline and timing context. Never reset the
    turn origin: a new 429 during the wait must also bar all sibling stages.
    """
    entered = perf_counter()
    started = timing.turn_started()
    if started is None:
        started = entered
    endpoints = (model, judge) if judge is not model else (model,)

    def available_at():
        ready = entered
        for endpoint in endpoints:
            gate = getattr(endpoint, "_rate_gate", None)
            if gate is None:
                continue
            received, until = gate
            if received >= started:
                raise RateLimited("model_rate_limited")
            ready = max(ready, until)
        return ready

    ready = available_at()
    if ready <= entered:
        return
    budget_ms = trace.get("budget_ms")
    if ready > entered + 3.2 or (budget_ms is not None and ready >= started + budget_ms / 1000):
        raise RateLimited("model_rate_limited")
    # An event loop timer may fire up to one clock tick early. Wait for the
    # original absolute deadline only. Never extend it for a new refusal.
    now = entered
    while now < ready:
        await asyncio.sleep(max(ready - now, .001))
        now = perf_counter()
        trace["admission_wait_ms"] = round((now - entered) * 1000, 2)
        if available_at() > ready or (budget_ms is not None and now >= started + budget_ms / 1000):
            raise RateLimited("model_rate_limited")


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
                  schema=None):
    job = live.payload(model, instruction, packet, limit)
    job["response_format"] = response_format(model, schema)
    window = window or RequestBudget(model)

    async def send(watch):
        if review is not None:
            pieces = model.events(job)
            if watch:
                return await _progressive(review, pieces, window.seconds)
            return await review.consume(pieces)
        stream_check = stage in {
            "speech_review", "source", "input_review", "stance_review", "coverage_review",
            "binding_review", "fact_repair", "part_repair", "relation_review", "feeling_review", "parent_review",
        } or (stage == "response" and schema is not None)
        if os.getenv("YINING_STREAM_REVIEWS", "0") == "1" and stream_check:
            # Keep the exact same job, schema, deadline and attempt budget.
            # events() validates the end marker and reports first content.
            # A valid-looking JSON prefix is never a completed verdict.
            return "".join([piece async for piece in model.events(job)])
        # A non-streaming reviewer has no observable progress signal. A
        # mid-window cancellation just requeues the identical prompt behind
        # the first one. The outer deadline still bounds the entire review.
        return await model._complete(job)

    async def invoke(watch=False):
        if rate_limited(model):
            raise RateLimited("model_rate_limited")
        try:
            return await send(watch)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429:
                now = perf_counter()
                delay = _retry_delay(exc.response.headers.get("Retry-After", ""))
                # Parallel requests can return out of order. A later short
                # delay cannot shorten an earlier instruction to back off.
                _, previous = getattr(model, "_rate_gate", (0., 0.))
                model._rate_gate = now, max(previous, now + delay)
            raise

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
            if not window.available or exc.response.status_code not in (502, 503, 504):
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
        if isinstance(review, ReviewStream):
            await review.discard_partial()
        try:
            return await invoke()
        except _BROKEN:
            # Preserve one reconnect for a half-closed pooled socket after a
            # timeout. This never creates a new validation or time budget.
            if not timed_out or getattr(review, "opening", None) and reactions.published():
                raise
            if isinstance(review, ReviewStream):
                await review.discard_partial()
            retry_trace[stage + "_reconnect"] = True
            return await invoke()

    with timing.stage(stage, retry=window.remaining < window.max_attempts):
        return await asyncio.wait_for(bounded(), max(0., window.deadline - perf_counter()))
