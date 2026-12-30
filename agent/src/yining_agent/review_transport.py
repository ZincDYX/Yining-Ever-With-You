"""One speech verdict, one deadline, at most one spare connection per turn.

The first completed response owns the decision, including a veto or invalid
JSON. This layer never sees the verdict and cannot shop for an approval.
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
MIN_REMAINING = .7


async def request(model, prompt, view, limit, *, schema, trace):
    window = model_request.RequestBudget(model, attempts=1)
    origin = timing.turn_started()
    if origin is not None and trace.get("budget_ms"):
        window.deadline = min(window.deadline, origin + trace["budget_ms"] / 1000 - .5)
    last = perf_counter()

    def progress():
        nonlocal last
        last = perf_counter()

    def available():
        return (not trace.get("review_rescue") and not getattr(model, "loopback", False)
                and window.deadline - perf_counter() >= MIN_REMAINING
                and not model_request.rate_limited(model) and not foreground_only(model))

    def send(*, spare=False):
        budget = window
        if spare:
            budget = model_request.RequestBudget(model, attempts=1)
            budget.deadline = window.deadline
        return model_request.request(
            model, prompt, view, limit, schema=schema, stage="speech_review", window=budget,
            on_content=progress, buffered_retry=spare)

    # On a single local worker a second job would sit behind the first.
    if not available():
        return await send()
    primary = asyncio.create_task(send())
    tasks = [primary]
    pending = {primary}
    try:
        while pending:
            remaining = window.deadline - perf_counter()
            if remaining <= 0:
                raise asyncio.TimeoutError
            idle = last + IDLE_SECONDS - perf_counter()
            wait = min(remaining, max(0., idle)) if available() else remaining
            done, pending = await asyncio.wait(pending, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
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
                    trace["review_transport"] = "original" if task is primary else "buffered"
                return result
            if available() and (not pending or perf_counter() - last >= IDLE_SECONDS):
                trace["review_rescue"] = "idle" if pending else "transport"
                tasks.append(asyncio.create_task(send(spare=True)))
                pending.add(tasks[-1])
            elif failure and not pending:
                raise failure
        raise asyncio.TimeoutError
    finally:
        await finish(*tasks)
