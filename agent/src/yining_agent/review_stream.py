"""Overlap independent review with generation, never publish unfinished content."""
import asyncio
import json


def projection(data, fields):
    return {key: data[key] for key in fields}


async def finish(*tasks):
    for task in tasks:
        if not task.done():
            task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


class ReviewStream:
    """An early verdict is reusable only for the exact final projection."""

    def __init__(self, fields, check, *, aliases=None, observe=None):
        self.fields = fields
        self.aliases = aliases or {}
        self.check = check
        self.observe = observe
        self.early = self.task = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.discard_partial()

    async def discard_partial(self):
        if self.task is not None:
            await finish(self.task)
            self.task = self.early = None

    def start_validated(self, validated):
        """Overlap an unavoidable vote with a different, slower observer."""
        if self.task is None:
            self.early = projection(validated.model_dump(mode="json"), self.fields)
            self.task = asyncio.create_task(self.check(self.early))

    def _offer(self, text):
        # A trailing field may be incomplete. Only parse a closed prefix of
        # the top-level object. Braces and commas in strings are JSON data.
        try:
            data = json.loads(text + "}")
        except ValueError:
            return
        if not isinstance(data, dict):
            return
        for source, target in self.aliases.items():
            if source in data and target not in data:
                data[target] = data[source]
        if self.observe and self.observe(data):
            self.observe = None
        if self.task is None and self.fields <= data.keys():
            self.early = projection(data, self.fields)
            self.task = asyncio.create_task(self.check(self.early))

    async def consume(self, pieces):
        raw = ""
        async for part in pieces:
            start = len(raw)
            raw += part
            if (self.task is None or self.observe) and len(raw) <= 8192 and "," in part:
                # At most one parse per chunk. Missing an opportunity costs
                # latency only. The complete document is always parsed again.
                self._offer(raw[:raw.rindex(",", start)])
        return raw

    def matches(self, validated):
        if self.task is None:
            return False
        final = projection(validated.model_dump(mode="json"), self.fields)
        # Compare JSON types too (in Python True == 1).
        return json.dumps(final, sort_keys=True) == json.dumps(self.early, sort_keys=True)

    async def resolve(self, validated):
        if self.task is not None:
            if self.matches(validated):
                return await self.task
            await finish(self.task)
        return await self.check(projection(validated.model_dump(mode="json"), self.fields))
