"""Exercise local stream ownership, approval and failures using synthetic PCM."""
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from yining_agent import speech
from yining_agent.api import LocalSpeech, create_app
from yining_agent.preview import DirectedPreview
from yining_agent.providers import ChatProvider


STYLE = dict(tone="curious", weight=.5, rate=1.)


def commit(preview, ticket, text, style=STYLE):
    voice = speech.delivery(SimpleNamespace(**style))
    plan = SimpleNamespace(provider="chat:test", speech_before=text, speech_style=voice)
    preview.commit(ticket, plan)
    return LocalSpeech(text=text, tone=voice.tone, rate=voice.rate, pitch=voice.pitch, locale="zh-CN")


def test_receive_first_block_only_after_commit_while_tail_is_rendering():
    release = Event()

    def render(text, direction):
        yield b"aa"
        assert release.wait(3)
        yield b"bb"

    preview = DirectedPreview(render)
    try:
        ticket = preview.start("抬頭看看。", STYLE)
        assert ticket[1].result(timeout=1)[0] == b"aa"
        assert not preview.last.done() and preview.approved is None
        assert preview.start("抬頭看看。", STYLE, reuse=ticket) is ticket
        body = commit(preview, ticket, "抬頭看看。")
        first, tail = preview.take(body)
        assert first == b"aa" and preview.take(body) is None
        release.set()
        assert list(tail) == [b"bb"]
    finally:
        release.set()
        preview.close()


def test_unplayed_draft_releases_worker_and_partial_audio_cannot_complete():
    closed = []

    def render(text, direction):
        try:
            yield b"aa"
            raise ValueError("internal")
        finally:
            closed.append(text)

    preview = DirectedPreview(render)
    try:
        rejected = preview.start("草稿。", STYLE)
        preview.last.result(timeout=1)
        assert closed == ["草稿。"]
        assert preview.take(commit(preview, rejected, "改稿。")) is None
        assert preview.take(commit(preview, rejected, "草稿。", dict(STYLE, tone="still"))) is None
        ticket = preview.start("第二句。", STYLE)
        first, tail = preview.take(commit(preview, ticket, "第二句。"))
        assert first == b"aa"
        with pytest.raises(RuntimeError, match="voice_preview_interrupted"):
            list(tail)
    finally:
        preview.close()


def test_local_stream_is_rendered_once_and_requires_explicit_opt_in(tmp_path, monkeypatch):
    calls = []

    def render(text, direction):
        calls.append(text)
        yield b"aa"
        yield b"bb"

    monkeypatch.delenv("YINING_VOICE_ENGINE", raising=False)
    monkeypatch.setattr(speech, "installed", lambda: True)
    model = ChatProvider("http://127.0.0.1:8000/v1", "synthetic", output="live")
    model.require_directed_voice = True
    model.speech_streamer = render
    with TestClient(create_app(tmp_path / "first.db", provider=model, local_voice=True)) as api:
        assert api.app.state.core.preview is None
    model.local_stream_preview = True
    with TestClient(create_app(tmp_path / "second.db", provider=model, local_voice=True)) as api:
        preview = api.app.state.core.preview
        ticket = preview.start("看看窗外。", STYLE)
        body = commit(preview, ticket, "看看窗外。")
        result = api.post("/v1/speech", headers={"X-Yining-Frames": "1"}, json=body.model_dump())
        assert result.status_code == 200 and result.headers["X-Yining-Voice"] == "directed"
        assert result.content == b"".join(speech.frames(b"aa", [b"bb"]))
        assert calls == ["看看窗外。"]
