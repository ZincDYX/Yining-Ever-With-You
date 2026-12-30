"""Bound stalled reads without replaying a visible response.

Generation elects a single producer on the first nonempty fragment. A judge
is selected only on completion, including a veto or invalid JSON. Never
inspect content here, change the evidence, or shop for an approval.
"""
import asyncio
from time import perf_counter

import httpx

from . import model_request, timing
from .provider_capacity import foreground_only
from .review_stream import finish


# Normal short votes return within this interval. Progress restarts only
# the silence timer, never the absolute deadline or the turn budget.
IDLE_SECONDS = 1.8
FIRST_TOKEN_SECONDS = 2.2
MIN_REMAINING = .7


async def request(model, prompt, view, limit, *, schema, trace, speaker=None, stage="speech_review"):
    generating = speaker is not None
    name = "generation" if generating else "binding" if stage == "binding_review" else "review"
    idle_seconds = FIRST_TOKEN_SECONDS if generating else IDLE_SECONDS
    window = model_request.RequestBudget(model, attempts=1)
    origin = timing.turn_started()
    if origin is not None and trace.get("budget_ms"):
        window.deadline = min(window.deadline, origin + trace["budget_ms"] / 1000 - .5)
    last = perf_counter()
    winner = None
    tasks = []

    def progress(spare):
        nonlocal last, winner
        last = perf_counter()
        if generating:
            if winner is not None and winner != spare:
                raise asyncio.CancelledError
            if winner is None and len(tasks) == 2:
                tasks[int(not spare)].cancel()
            winner = spare

    def available():
        return (winner is None and not trace.get(name + "_rescue") and not getattr(model, "loopback", False)
                and window.deadline - perf_counter() >= MIN_REMAINING
                and not model_request.rate_limited(model) and not foreground_only(model))

    def send(*, spare=False):
        budget = window
        if spare:
            budget = model_request.RequestBudget(model, attempts=1)
            budget.deadline = window.deadline
        return model_request.request(model, prompt, view, limit, review=speaker, schema=schema,
                                     stage="response" if generating else stage, window=budget,
                                     on_content=lambda: progress(spare), buffered_retry=spare)

    # On a single local worker a second job would sit behind the first.
    if not available():
        return await send()
    primary = asyncio.create_task(send())
    tasks.append(primary)
    pending = {primary}
    try:
        while pending:
            remaining = window.deadline - perf_counter()
            if remaining <= 0:
                raise asyncio.TimeoutError
            idle = last + idle_seconds - perf_counter()
            wait = min(remaining, max(0., idle)) if available() else remaining
            done, pending = await asyncio.wait(pending, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
            if winner is not None:
                if len(tasks) > 1:
                    trace["generation_transport"] = "spare" if winner else "original"
                return await tasks[int(winner)]
            failure = None
            for task in tasks:  # Prefer the original response on a tie.
                if task not in done:
                    continue
                try:
                    result = task.result()
                except (OSError, asyncio.TimeoutError, httpx.TimeoutException, httpx.NetworkError,
                        httpx.RemoteProtocolError, httpx.HTTPStatusError) as exc:
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in (502, 504):
                        raise
                    failure = exc
                    continue
                if len(tasks) > 1:
                    trace[name + "_transport"] = "original" if task is primary else "buffered"
                return result
            if available() and (not pending or perf_counter() - last >= idle_seconds):
                trace[name + "_rescue"] = "idle" if pending else "transport"
                tasks.append(asyncio.create_task(send(spare=True)))
                pending.add(tasks[-1])
            elif failure and not pending:
                raise failure
        raise asyncio.TimeoutError
    finally:
        await finish(*tasks)
