"""One optional listening cue and one verified opening per negotiated Unity turn."""

import asyncio
from contextvars import ContextVar
from dataclasses import dataclass
import json
from math import isfinite
from time import perf_counter

from .contracts import TurnPlan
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
    opening: asyncio.Future
    start: float

    def close(self):
        for signal in (self.ready, self.opening):
            if not signal.done():
                signal.cancel()


_channel = ContextVar("listening_cue", default=None)


def enabled() -> bool:
    return _channel.get() is not None


def opening_signal() -> asyncio.Future | None:
    """For asyncio.wait only. The transport owns the result and cancellation."""
    channel = _channel.get()
    return channel.opening if channel else None


def published() -> TurnPlan | None:
    signal = opening_signal()
    if signal is not None and signal.done() and not signal.cancelled():
        return TurnPlan.model_validate_json(signal.result())
    return None


def publish(plan: TurnPlan) -> bool:
    """Freeze an approved, speech-only plan before the state transaction finishes."""
    channel = _channel.get()
    if (not channel or channel.opening.done() or not isinstance(plan, TurnPlan)
            or plan.turn_id != channel.turn_id or not plan.provider.startswith("chat:")
            or plan.initiative != "speak" or plan.movement != "stay" or plan.actions
            or plan.follow_up_policy != "none" or not plan.speech_before.strip()):
        return False
    channel.opening.set_result(plan.model_dump_json())
    return True


def instruction():
    return INSTRUCTION if _channel.get() else ""


def offer(value, trace):
    """A partial stream cannot send dialogue, commands, a target or a state change."""
    channel = _channel.get()
    if (not channel or channel.ready.done() or channel.opening.done()
            or not isinstance(value, list) or len(value) != 3):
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
    """Retain the legacy response if neither early signal wins the race."""
    from .live import delivery as checked_delivery

    loop = asyncio.get_running_loop()
    channel = _Channel(req.turn_id, loop.create_future(), loop.create_future(), perf_counter())
    reset = _channel.set(channel)
    try:
        turn = asyncio.create_task(checked_delivery(core, req))
    finally:
        _channel.reset(reset)

    async def stream():
        try:
            # Arm this finally before handing ownership to the HTTP response.
            # Closing a never-started async generator otherwise skips cleanup.
            yield None
            if channel.ready.done():
                yield channel.ready.result()
            await asyncio.wait((turn, channel.opening), return_when=asyncio.FIRST_COMPLETED)
            if channel.opening.done():
                # Unity plays only the prefix and waits for a matching plan.
                # An identical final frame acknowledges it without a second playback.
                opening = channel.opening.result()
                if turn.done():
                    turn.result()  # Do not play if cancellation or failure is already known.
                yield opening + "\n"
                plan, frames = await turn
                if frames is not None or plan.model_dump_json() != opening:
                    raise ValueError("committed plan differs from published opening")
                yield opening + "\n"
                return
            plan, frames = await turn
            if frames is None:
                yield '{"type":"final","plan":' + plan.model_dump_json() + "}\n"
            else:
                async for frame in frames:
                    yield frame
        finally:
            channel.close()
            await finish(turn)

    try:
        await asyncio.wait((turn, channel.ready, channel.opening), return_when=asyncio.FIRST_COMPLETED)
        if turn.done():
            result = turn.result()
            if not channel.opening.done():
                channel.close()
                return result
        frames = stream()
        await anext(frames)
        return None, frames
    except BaseException:
        channel.close()
        await finish(turn)
        raise
