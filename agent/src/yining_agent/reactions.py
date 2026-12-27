"""One reversible, non-verbal listening cue per negotiated Unity request."""

import asyncio
from contextvars import ContextVar
from dataclasses import dataclass
import json
from math import isfinite
from time import perf_counter

from .review_stream import finish


INSTRUCTION = """
本輪使用即時表演。在最外層 JSON 的第一個欄位先輸出 listen，之後接原來所有欄位，其他順序不變。
listen 是三元素陣列 [表情,強度,視線]，表示剛聽到這句、還沒開口時短暫流露的反應。
根據當下關係、上一刻的情緒、玩家的處境和眼前情景決定。可以克制、遲疑或只移開視線，接下來說話時可逐漸改變。
表情只用 neutral/happy/sad/angry/surprised/relaxed。強度 0 到 1，視線只用 player/away。這不代表承認事實、同意要求或完成動作。
"""
_FACES = frozenset(("neutral", "happy", "sad", "angry", "surprised", "relaxed"))


@dataclass
class _Channel:
    turn_id: str
    ready: asyncio.Future
    start: float


_channel = ContextVar("listening_cue", default=None)


def instruction():
    return INSTRUCTION if _channel.get() else ""


def offer(value, trace):
    """A partial stream cannot send dialogue, commands, a target or a state change."""
    channel = _channel.get()
    if not channel or channel.ready.done() or not isinstance(value, list) or len(value) != 3:
        return
    face, weight, gaze = value
    if (not isinstance(face, str) or face not in _FACES or gaze not in ("player", "away")
            or type(weight) not in (float, int) or not 0 <= weight <= 1 or not isfinite(weight)):
        return
    cue = dict(type="reaction", turn_id=channel.turn_id,
               expression=dict(preset=face, weight=round(weight, 3), transition_seconds=.32),
               gaze=dict(kind=gaze))
    trace["reaction_ms"] = round((perf_counter() - channel.start) * 1000, 2)
    trace["reaction_preset"] = face
    channel.ready.set_result(json.dumps(cue, separators=(",", ":")) + "\n")


async def delivery(core, req):
    """Keep normal HTTP errors and transport when no early cue is produced.

    A cue has its own frame type. Only a committed plan may use the older
    opening/extension pair. Cancel the owned turn on disconnect.
    """
    from .live import delivery as checked_delivery

    ready = asyncio.get_running_loop().create_future()
    reset = _channel.set(_Channel(req.turn_id, ready, perf_counter()))
    try:
        turn = asyncio.create_task(checked_delivery(core, req))
    finally:
        _channel.reset(reset)

    async def stream():
        try:
            yield ready.result()
            plan, frames = await turn
            if frames is None:
                yield '{"type":"final","plan":' + plan.model_dump_json() + "}\n"
            else:
                async for frame in frames:
                    yield frame
        finally:
            await finish(turn)

    try:
        await asyncio.wait((turn, ready), return_when=asyncio.FIRST_COMPLETED)
        if turn.done():
            return turn.result()
        return None, stream()
    except BaseException:
        await finish(turn)
        raise
    finally:
        if not ready.done():
            ready.cancel()
