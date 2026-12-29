"""Offline shared-device scheduling checks. No speech engine or model needed."""
import asyncio
from threading import Event

import pytest
from fastapi.testclient import TestClient

from yining_agent import model_request, speech
from yining_agent.api import LocalSpeech, create_app
from yining_agent.providers import ChatProvider
from yining_agent.voice_priority import VoicePriority


def provider():
    return ChatProvider("http://127.0.0.1:8000/v1", "synthetic", output="live")


@pytest.mark.parametrize("enabled", [True, False])
def test_one_lease_until_first_nonzero_pcm_with_reused_preview_and_direct_stream(tmp_path, monkeypatch, enabled):
    events = []
    model = provider()

    def render(text, direction):
        events.append("start")
        yield bytes(8)
        events.append("pcm")
        yield b"aa"
        events.append("tail")
        yield b"bb"

    monkeypatch.delenv("YINING_VOICE_ENGINE", raising=False)
    monkeypatch.delenv("YINING_SHARED_VOICE_GPU", raising=False)
    monkeypatch.setattr(speech, "installed", lambda: True)
    model.require_directed_voice = model.local_stream_preview = True
    model.speech_streamer = render
    if enabled:
        model.set_voice_priority = events.append
    expected = [1., "start", "pcm", 0., "tail"] if enabled else ["start", "pcm", "tail"]
    with TestClient(create_app(tmp_path / "trial.db", provider=model, local_voice=True)) as client:
        preview = client.app.state.core.preview
        style = dict(tone="gentle", rate=1., weight=.5)
        ticket = preview.start("test", style)
        assert preview.start("test", style, reuse=ticket) is ticket
        preview.last.result(timeout=2)
        assert events == expected
        assert preview.approved is None
        body = LocalSpeech(text="direct", locale="zh-CN")
        reply = client.post("/v1/speech", headers={"X-Yining-Frames": "1"}, json=body.model_dump())
        assert reply.content == b"".join(speech.frames(bytes(8), [b"aa", b"bb"]))
        assert events == expected * 2


@pytest.mark.parametrize("setting,cuda,enabled", [
    (None, True, False), ("0", True, False), ("1", False, False), ("1", True, True),
])
def test_launcher_only_defers_for_explicit_shared_gpu(tmp_path, monkeypatch, setting, cuda, enabled):
    monkeypatch.setattr(speech, "installed", lambda: True)
    if setting is None:
        monkeypatch.delenv("YINING_SHARED_VOICE_GPU", raising=False)
    else:
        monkeypatch.setenv("YINING_SHARED_VOICE_GPU", setting)
    model = provider()
    model.require_directed_voice = True
    model.local_stream_preview = cuda
    model.speech_streamer = lambda *_: iter([b"aa"])
    with TestClient(create_app(tmp_path / "launch.db", provider=model, local_voice=True)) as client:
        priority = model._capacity.voice_priority
        assert (priority is not None) is enabled
        if enabled:
            assert client.app.state.core.preview.priority is priority


def test_timeout_preemption_and_stale_release():
    events, resumed = [], Event()

    def notify(seconds):
        events.append(seconds)
        if not seconds:
            resumed.set()

    priority = VoicePriority(notify, .1)
    old = priority.acquire()
    active = priority.acquire()
    old()
    assert events == [.1, .1]
    assert resumed.wait(2)
    active()
    assert events == [.1, .1, 0.]


def test_generator_close_invalid_pcm_and_failed_hook_all_release():
    body = LocalSpeech(text="test", locale="zh-CN")
    events = []
    priority = VoicePriority(events.append)
    stream = speech.directed_chunks(lambda *_: iter([bytes(4)]), body, priority=priority)
    assert next(stream) == bytes(4)
    stream.close()
    with pytest.raises(ValueError, match="bad_voice_pcm"):
        list(speech.directed_chunks(lambda *_: iter([b"x"]), body, priority=priority))
    assert events == [1., 0., 1., 0.]

    def broken(seconds):
        raise RuntimeError

    assert list(speech.directed_chunks(lambda *_: iter([b"aa"]), body, priority=VoicePriority(broken))) == [b"aa"]


@pytest.mark.parametrize("hook", [None, lambda seconds: None])
def test_only_deferrable_submissions_wait_cancellation_does_not_drop_another_call(monkeypatch, hook):
    monkeypatch.delenv("YINING_STREAM_REVIEWS", raising=False)
    model = provider()
    sent = []

    async def complete(job):
        sent.append(job["messages"][0]["content"])
        return "{}"

    model._complete = complete
    model._capacity.voice_priority = VoicePriority(hook)

    async def run():
        release = model._capacity.voice_priority.acquire()
        try:
            waiting = asyncio.create_task(model_request.request(model, "wait", {}, 20, stage="binding_review"))
            cancelled = asyncio.create_task(model_request.request(model, "stop", {}, 20, stage="fact_repair"))
            await model_request.request(model, "now", {}, 20, stage="speech_review")
            await asyncio.sleep(.02)
            assert sent == ["now"]
            cancelled.cancel()
            with pytest.raises(asyncio.CancelledError):
                await cancelled
        finally:
            release()
        assert await asyncio.wait_for(waiting, .5) == "{}"
        assert sent == ["now", "wait"]

    asyncio.run(run())
