"""Briefly yield a shared accelerator to the start of a directed PCM stream."""
import asyncio
from threading import Lock, Timer
from time import monotonic


# The initial interpretation, source attribution and speech approvals must
# remain runnable. Repairs and state-only work can wait for the first PCM.
DEFERRABLE = frozenset({
    "input_review", "binding_review", "fact_repair", "affect_repair",
    "feeling_review", "relation_review", "parent_review", "social_review",
})


class VoicePriority:
    """A provider-owned hint, never a dependency between synthesis and approval.

    The synchronous hook runs on a worker thread. It must return promptly,
    expire its own pause after the given seconds and resume immediately on 0.
    No model request is discarded. A new render supersedes an older lease.
    """

    def __init__(self, hook=None, seconds=1.):
        self._hook = hook
        self._seconds = seconds
        self._lock = Lock()
        self._timer = None
        self._until = 0.

    def _notify(self, seconds):
        if self._hook is None:
            return True
        try:
            self._hook(seconds)
            return True
        except Exception:
            # Losing a scheduling hint must never fail a voice request.
            return False

    def acquire(self):
        def release():
            with self._lock:
                if self._timer is timer:
                    timer.cancel()
                    self._timer = None
                    self._until = 0.
                    self._notify(0.)

        timer = Timer(self._seconds, release)
        timer.daemon = True
        with self._lock:
            if self._timer:
                self._timer.cancel()
            self._timer = timer
            self._until = monotonic() + self._seconds
            if self._notify(self._seconds):
                timer.start()
                return release
        release()
        return None

    async def wait(self):
        # Never take a synthesis-thread lock on the event loop. A stream of
        # new previews cannot extend the original caller's wait indefinitely.
        deadline = self._until
        while (remaining := min(self._until, deadline) - monotonic()) > 0:
            await asyncio.sleep(min(.01, remaining))
