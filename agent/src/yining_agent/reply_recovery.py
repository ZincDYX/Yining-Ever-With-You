"""Bound expensive speech recovery to the lifetime of one turn."""
import asyncio
from collections.abc import Awaitable, Callable
from time import perf_counter

from .review_stream import finish


class ReplyRecovery:
    """One revised performance and one independent, fact-free response at most.

    Neither the editor nor the fallback can grant a memory write or an action.
    The budget is separate from transport retries and input interpretation.
    It belongs to one run, never to a provider, player or saved conversation.
    """

    def __init__(self, deadline: float, alternative: Callable[[Callable[[str], bool] | None], Awaitable], trace: dict):
        self.deadline = deadline
        self._alternative = alternative
        self._pending = None
        self._revision = None
        self._setting = None
        self._questions = ()
        self._trace = trace

    @property
    def started(self):
        return self._pending is not None

    @property
    def revised(self):
        return self._revision is not None

    def reserve(self, reason: str) -> bool:
        if self.revised:
            self._trace["redundant_revision_skipped"] = True
            return False
        self._revision = reason
        self._trace["reply_revision"] = reason
        return True

    async def uncertainty(self, *, accept=None):
        """Share success, refusal and failure. A waiter cannot restart the producer."""
        if self._pending is None:
            if perf_counter() >= self.deadline:
                raise asyncio.TimeoutError
            self._pending = asyncio.create_task(self._alternative(accept))
        else:
            self._trace["alternative_reused"] = True
        result = await asyncio.shield(self._pending)
        if result and accept is not None and not accept(result[1]):
            return None
        return result

    async def authored(self, questions, build):
        """A speculative biography may be reused only for identical obligations."""
        key = tuple(questions)
        if self._setting is None:
            if perf_counter() >= self.deadline:
                raise asyncio.TimeoutError
            self._questions = key
            self._setting = asyncio.create_task(build())
        elif self._questions != key:
            return None
        return await asyncio.shield(self._setting)

    async def close(self):
        await finish(*(task for task in (self._pending, self._setting) if task is not None))
