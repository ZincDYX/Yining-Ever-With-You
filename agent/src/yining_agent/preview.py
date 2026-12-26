"""Overlap the first local CPU breath with review. No external synthesis or playback."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as PreviewTimeout
from hashlib import sha256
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

    def start(self, text, direction, *, reuse=None):
        style = speech.delivery(SimpleNamespace(**direction))
        body = SimpleNamespace(text=text, locale="zh-CN", tone=style.tone, rate=style.rate, pitch=style.pitch)
        if reuse and reuse[0] == _identity(body):
            return reuse
        with self.lock:
            if self.last is not None and not self.last.done():
                return None
            self.last = self.executor.submit(self._start, body)
            return _identity(body), self.last

    def commit(self, ticket, plan):
        if not ticket or not plan.provider.startswith("chat:"):
            return
        body = SimpleNamespace(text=plan.speech_before, **plan.speech_style.model_dump())
        if ticket[0] == _identity(body):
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
            # The CPU worker is still occupied. Let the endpoint select the
            # independent fallback instead of starting a competing render.
            raise ValueError("voice_preview_timeout") from None
        except speech.UNAVAILABLE:
            return None

    def close(self):
        self.executor.shutdown(wait=True, cancel_futures=True)
        self.last = self.approved = None
