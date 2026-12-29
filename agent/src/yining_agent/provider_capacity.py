"""One admission decision per HTTP call, shared by foreground and journal work."""
from contextlib import contextmanager
from contextvars import ContextVar
from email.utils import parsedate_to_datetime
from time import time

import httpx

from . import timing


class RateLimited(httpx.HTTPError):
    """Local suppression after a 429. No HTTP request was sent."""

    def __init__(self, message="model_rate_limited"):
        super().__init__(message)


class ServiceUnavailable(httpx.HTTPError):
    """Local suppression after a 503. No HTTP request was sent."""

    def __init__(self, message="model_service_unavailable"):
        super().__init__(message)


def is_overloaded(exc):
    return (isinstance(exc, (RateLimited, ServiceUnavailable)) or
            isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (429, 503))


def retry_delay(value, *, clock=time):
    """Retry-After is an integer delay or HTTP date. Never retain the header."""
    value = value.strip()
    if value.isascii() and value.isdecimal() and len(value) <= 12:
        return int(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is not None:
            return max(0., date.timestamp() - clock())
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return 3.


def background_pause(response):
    return 60. if response.status_code == 429 and not response.headers.get("Retry-After", "").strip() else 0.


class Capacity:
    """Owned by a provider, never shared across independent configurations."""
    def __init__(self):
        self.gate = None
        self.refusal = RateLimited
        self.generation = 0
        self.reserve_until = 0.
        self.voice_priority = None

    def limited(self, now):
        if not self.gate:
            return False
        received, until = self.gate
        started = timing.turn_started()
        return now < until or (started is not None and started <= received)

    def record(self, response, now, generation, *, probing=False):
        """Only the first unqualified 503 permits one immediate recovery probe."""
        unavailable = response.status_code == 503
        header = response.headers.get("Retry-After", "").strip()
        blocked = self.limited(now)
        # Ignore late, unqualified 503s from the same burst, even when the
        # recovery probe has already succeeded. Always obey new instructions.
        if unavailable and not header and (generation != self.generation or (blocked and not probing)):
            return None
        # A short retry is appropriate for the next player turn, but
        # speculative work should not consume the first available slot.
        # On an unspecified 429 reserve a minute for foreground requests.
        self.reserve_until = max(self.reserve_until, now + background_pause(response))
        previous = self.gate[1] if self.gate else 0.
        until = now + retry_delay(header)
        if until >= previous:
            self.refusal = ServiceUnavailable if unavailable else RateLimited
        self.generation += 1
        self.gate = now, max(previous, until)
        if unavailable and not header and not blocked and not probing:
            return self.gate


def capacity(model):
    state = getattr(model, "_capacity", None)
    if state is None:
        state = Capacity()
        model._capacity = state
    return state


def foreground_only(*providers):
    now = timing.perf_counter()
    return any(p is not None and now < capacity(p).reserve_until for p in providers)


_wrapped = ContextVar("guarded_payload", default=None)


class Admission:
    """A retry belongs to the same logical call, never to another stage."""

    def __init__(self, model):
        self.state = capacity(model)
        self.probe = None

    def received(self):
        # The first usable SSE fragment can schedule its own audit before
        # the stream ends. Release only the exact probe's original gate.
        if self._testing is not None and self.state.gate is self._testing:
            self.state.gate = None
        self._testing = None

    @contextmanager
    def attempt(self):
        generation = self.state.generation
        self._testing, self.probe = self.probe, None
        probing = self._testing is not None and self.state.gate is self._testing
        if not probing and self.state.limited(timing.perf_counter()):
            raise self.state.refusal()
        try:
            yield
        except httpx.HTTPStatusError as exc:
            if is_overloaded(exc):
                self.probe = self.state.record(exc.response, timing.perf_counter(), generation, probing=probing)
            raise
        else:
            self.received()

    @contextmanager
    def wrapped(self, payload):
        token = _wrapped.set((payload, self.state, self.state.generation))
        try:
            with self.attempt():
                yield
        finally:
            _wrapped.reset(token)


@contextmanager
def transport(model, payload):
    # Direct completions and SSE also need the guard. A managed call may run
    # its SSE consumer in a child task, so match the identical payload only.
    active = _wrapped.get()
    if active and active[0] is payload and active[1] is model._capacity:
        # A sibling may have closed admission between scheduling an SSE
        # consumer and its actual start. Do not count this as transport.
        if active[2] != model._capacity.generation and model._capacity.limited(timing.perf_counter()):
            raise model._capacity.refusal()
        yield
    else:
        with Admission(model).attempt():
            yield
