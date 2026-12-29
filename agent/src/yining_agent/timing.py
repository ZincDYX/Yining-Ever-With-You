"""Per-turn transport costs. No prompts, identifiers, responses or exception text."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import count
from time import perf_counter

import httpx


STAGES = frozenset({
    "interpretation", "response", "source", "input_review", "speech_review",
    "social_review", "relation_review", "parent_review", "stance_review",
    "feeling_review", "intent_review", "present_review", "binding_review",
    "clause_review", "life_draft", "life_review", "affect_repair", "fact_repair",
    "privacy", "coverage_review", "part_repair", "auxiliary",
})
FIELDS = frozenset({
    "calls", "retries", "total_ms", "first_content_ms", "timeouts", "failed", "cancelled",
    "start_ms", "end_ms", "rate_limited", "gateway_errors",
})
_turn = ContextVar("model_calls", default=None)
_request = ContextVar("model_request", default=None)


def turn_started():
    """Sibling calls share a monotonic origin, including deferred reviews."""
    current = _turn.get()
    return current[1] if current else None


def request_count():
    """Count actual transport starts at a publication boundary, including retries."""
    current = _turn.get()
    return sum(stage["calls"] for stage in current[0].values()) if current else 0


@contextmanager
def collect(trace):
    """Sibling tasks share counters. A completed trace never retains mutable task state."""
    rows = {}
    turn = _turn.set((rows, perf_counter()))
    request = _request.set(None)
    try:
        yield
    finally:
        _request.reset(request)
        _turn.reset(turn)
        if rows:
            trace["model_calls"] = {key: row.copy() for key, row in rows.items()}


@contextmanager
def stage(name, *, retry=False):
    """A schema correction continues the same logical task as its first prompt."""
    token = _request.set((name if name in STAGES else "auxiliary", count(int(retry))))
    try:
        yield
    finally:
        _request.reset(token)


@contextmanager
def attempt():
    """Measure transport occupancy, which may overlap across parallel calls.

    start_ms and end_ms bound the stage relative to collection start. The first
    public content delay is relative to the attempt that produced it. An outer
    deadline cancels the task, while transport timeouts count as failures.
    """
    current = _turn.get()
    if current is None:
        yield None
        return
    rows, origin = current
    start = perf_counter()
    group = _request.get()
    key = group[0] if group else "auxiliary"
    row = rows.setdefault(key, dict(calls=0, retries=0, failed=0, timeouts=0, cancelled=0,
                                    rate_limited=0, gateway_errors=0, total_ms=0.,
                                    start_ms=round((start - origin) * 1000, 2)))
    row["calls"] += 1
    if group and next(group[1]):
        row["retries"] += 1

    def first_content():
        if "first_content_ms" not in row:
            row["first_content_ms"] = round((perf_counter() - start) * 1000, 2)

    try:
        yield first_content
    except (asyncio.CancelledError, GeneratorExit):
        row["cancelled"] += 1
        raise
    except Exception as error:
        row["failed"] += 1
        if isinstance(error, (asyncio.TimeoutError, httpx.TimeoutException)):
            row["timeouts"] += 1
        elif isinstance(error, httpx.HTTPStatusError):
            if error.response.status_code == 429:
                row["rate_limited"] += 1
            elif error.response.status_code in (502, 503, 504):
                row["gateway_errors"] += 1
        raise
    finally:
        end = perf_counter()
        row["end_ms"] = round((end - origin) * 1000, 2)
        row["total_ms"] = round(row["total_ms"] + (end - start) * 1000, 2)
