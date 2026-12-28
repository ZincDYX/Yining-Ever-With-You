"""Match Unity playback boundaries to the exact approved local voice job."""
import asyncio
import json
from threading import Event
from types import SimpleNamespace

import pytest

from test_episodes import app, ask
from test_opening_transport import plan
from test_turn_proposal import plain
from test_verified_opening import split
from yining_agent import live, speech
from yining_agent.preview import DirectedPreview


def test_withheld_early_clearance_still_reuses_the_complete_reviewed_draft():
    with app() as (client, model):
        preview = split(client, model, wait_for_commit=False, approve=False)
        text = "我還想再坐一會兒。你也留下來好不好？"
        trace, frames, req = ask(client, model, "這裡坐著挺舒服的。", spoken=text, update=plain(text))
        assert not trace["error"] and not trace.get("oral_finalized")
        assert not model.sent and not any(model.early)
        assert preview.started == [text] and preview.approval.is_set()
        assert [f["speech_before"] for f in frames] == [text]
        assert trace["whole_preview"]
        # The retry has no access to the original in-memory voice job.
        body = SimpleNamespace(text=text, **frames[0]["speech_style"])
        assert preview.take(body) is not None
        replay = client.post("/v1/turns", json=req, headers={"Accept": "application/x-ndjson"})
        assert list(map(json.loads, replay.text.splitlines())) == frames
        assert len(preview.commits) == 1 and preview.started == [text]
        assert preview.take(body) is None


@pytest.mark.parametrize("draft", ["whole", "prefix", "changed", "tone", "pitch", "rate"])
def test_playback_boundary_is_per_turn_and_preserves_style_checks(draft):
    first = "還有好多時間呢。"
    text = first + "要不要再聊一會兒？"
    prepared = {"prefix": first, "changed": text + "好嗎？"}.get(draft, text)
    style = dict(tone="gentle", weight=.6, rate=1.)
    final = speech.delivery(SimpleNamespace(**style))
    if draft in ("tone", "pitch", "rate"):
        final = final.model_copy(update={draft: "still" if draft == "tone" else 1.1})
    message = plan().model_copy(update={"speech_before": text, "speech_style": final})
    finish = Event()

    def render(words, direction):
        yield b"aa"
        assert finish.wait(3)
        yield b"bb"

    preview = DirectedPreview(render)
    try:
        ticket = preview.start(prepared, style)
        ticket[1].result(timeout=2)
        assert preview.approved is None

        async def turn(req):
            trace = {}
            playback = live.preview_plan(preview, req, message, episodes=True, trace=trace)
            assert bool(trace.get("whole_preview")) == (draft == "whole" and req is not None)
            preview.commit(req, playback)
            return message

        async def deliver(req):
            initial, frames = await live.delivery(SimpleNamespace(provider=SimpleNamespace(episodes=True),
                                                                  turn=turn), req)
            if frames is None:
                return [initial.speech_before]
            return [json.loads(frame)["speech_before"] async for frame in frames]

        assert asyncio.run(deliver(ticket)) == ([text] if draft == "whole" else [first, text])
        assert not preview.last.done()  # No need to drain the job before starting playback.
        body = SimpleNamespace(text=prepared, **final.model_dump())
        ready = preview.take(body)
        assert bool(ready) == (draft in ("whole", "prefix"))
        if ready:
            assert ready[0] == b"aa" and preview.take(body) is None
        # A different request without a preview must still use standard framing.
        assert asyncio.run(deliver(None)) == [first, text]
    finally:
        finish.set()
        preview.close()
