"""Overlap opt-in local synthesis with review. No external synthesis or playback."""
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as PreviewTimeout
from hashlib import sha256
from queue import SimpleQueue
from threading import Lock
from time import monotonic
from types import SimpleNamespace

from . import speech


def _identity(body):
    return (sha256(body.text.encode()).digest(), body.tone, round(body.rate, 4), round(body.pitch, 4))


class SpeechPreview:
    """One in-process job; a draft cannot be retrieved until the final plan commits."""

    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="voice-preview")
        self.lock = Lock()
        self.last = self.approved = None

    @staticmethod
    def _start(body):
        chunks = speech.render(body)
        return next(chunks), chunks

    def _schedule(self, body):
        job = self.executor.submit(self._start, body)
        return job, job

    @staticmethod
    def _body(text, direction):
        style = speech.delivery(SimpleNamespace(**direction))
        return SimpleNamespace(text=text, locale="zh-CN", tone=style.tone, rate=style.rate, pitch=style.pitch)

    @classmethod
    def reusable(cls, ticket, text, direction):
        return bool(ticket and ticket[0] == _identity(cls._body(text, direction)))

    def start(self, text, direction, *, reuse=None):
        body = self._body(text, direction)
        if reuse and reuse[0] == _identity(body):
            return reuse
        with self.lock:
            if self.last is not None and not self.last.done():
                return None
            self.last, first = self._schedule(body)
            return _identity(body), first

    @staticmethod
    def matches(ticket, plan):
        if not ticket or not plan.provider.startswith("chat:"):
            return False
        body = SimpleNamespace(text=plan.speech_before, **plan.speech_style.model_dump())
        return ticket[0] == _identity(body)

    def commit(self, ticket, plan):
        if self.matches(ticket, plan):
            with self.lock:
                self.approved = (*ticket, monotonic() + 12)

    def take(self, body):
        with self.lock:
            entry = self.approved
            if not entry or entry[0] != _identity(body):
                return None
            self.approved = None
        if entry[2] < monotonic():
            return None
        try:
            return entry[1].result(timeout=4)
        except PreviewTimeout:
            # The worker is still occupied. Do not start a competing render.
            raise ValueError("voice_preview_timeout") from None
        except speech.UNAVAILABLE:
            return None

    def close(self):
        self.executor.shutdown(wait=True, cancel_futures=True)
        self.last = self.approved = None


class DirectedPreview(SpeechPreview):
    """Warm the single local streaming worker without lending its lock to a draft."""

    def __init__(self, streamer, *, priority=None):
        super().__init__()
        self.streamer = streamer
        self.priority = priority

    def _schedule(self, body):
        first = Future()
        return self.executor.submit(self._render, body, first), first

    def _render(self, body, first):
        # The worker holds its pipe lock until EOF. Drain even a rejected or
        # disconnected draft. directed_chunks caps each job at 60 s of PCM.
        tail = SimpleQueue()
        try:
            chunks = speech.directed_chunks(self.streamer, body, priority=self.priority)
            first.set_result((next(chunks), self._remaining(tail)))
            for chunk in chunks:
                tail.put(chunk)
        except Exception:
            if not first.done():
                first.set_exception(ValueError("voice_preview_unavailable"))
            else:
                tail.put(b"")  # A partial line must not be acknowledged as complete.
        finally:
            tail.put(None)

    @staticmethod
    def _remaining(tail):
        while (chunk := tail.get()) is not None:
            if not chunk:
                raise RuntimeError("voice_preview_interrupted")
            yield chunk
