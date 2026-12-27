"""Schedule independent checks as soon as their inputs close in a streamed object."""
import asyncio
import json
from time import perf_counter

from .review_stream import finish


class DraftAudit:
    """An early result is usable only for the exact final prompt and schema."""

    def __init__(self, check, trace):
        self.check = check
        self.trace = trace
        self.task = self.key = None

    @staticmethod
    def identity(mode, view):
        # Include the full judge view, including the evidence, actor history,
        # presentation restrictions and (for read-only turns) emotion vector.
        return mode, json.dumps(view, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    def offer(self, mode, view):
        if self.task is None:
            self.key = self.identity(mode, view)
            self.start = perf_counter()
            self.task = asyncio.create_task(self.check(mode, view))

    async def resolve(self, mode, view):
        if self.task is not None:
            same = self.key == self.identity(mode, view)
            self.trace["audit_reused"] = same
            if same:
                self.trace["audit_lead_ms"] = round((perf_counter() - self.start) * 1000, 2)
                return await self.task
            await self.reset()
        return await self.check(mode, view)

    async def reset(self):
        if self.task is not None:
            await finish(self.task)
            self.task = self.key = None


class ClosedFields:
    """Observe complete fields, never synthesize characters inside a string or array.

    Commas and braces can span arbitrary SSE chunks. A synthetic closing brace
    is used only to parse a projection. The complete wire response still goes
    through normal decoding and validation, including on non-streaming gateways.
    """

    def __init__(self, offer):
        self.offer = offer
        self.depth = 0
        self.quoted = self.escaped = False

    def feed(self, raw, start):
        if len(raw) > 8192:
            return
        boundary = None
        for i in range(start, len(raw)):
            ch = raw[i]
            if self.quoted:
                if self.escaped:
                    self.escaped = False
                elif ch == "\\":
                    self.escaped = True
                elif ch == '"':
                    self.quoted = False
            elif ch == '"':
                self.quoted = True
            elif ch in "{[":
                self.depth += 1
            elif ch in "}]":
                self.depth -= 1
                if self.depth == 1:
                    boundary = (i + 1, 1)
            elif ch == "," and self.depth in (1, 2):
                boundary = (i, self.depth)
        if boundary is None:
            return
        end, depth = boundary
        try:
            data = json.loads(raw[:end] + "}" * depth)
        except ValueError:
            return
        if isinstance(data, dict):
            self.offer(data)
