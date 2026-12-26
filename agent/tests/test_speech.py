"""Use synthetic PCM for protocol tests. No model, device or recording required."""

import asyncio
import io
import os
import struct
import wave
from threading import BoundedSemaphore
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from yining_agent import speech
from yining_agent.api import LocalSpeech, LocalStream, create_app
from yining_agent.providers import MockProvider


def test_delivery_preserves_personality_and_mandarin_breaks():
    bright = speech.delivery(SimpleNamespace(tone="bright", rate=1.05, weight=.9))
    soft = speech.delivery(SimpleNamespace(tone="soft", rate=.92, weight=.9))
    assert soft.volume < bright.volume <= 1
    assert soft.pitch < 1 < bright.pitch
    start, end = speech.phrases("欸，你記得這本書啊？我以為你早忘了。")
    assert start == "欸，你記得這本書啊？" and end == "我以為你早忘了。"
    assert speech.pace(bright, start, 0)[0] > speech.pace(bright, end, 1)[0]
    assert speech.pace(soft, "等一下…", 0)[2] > speech.pace(soft, end, 0)[2]


@pytest.mark.parametrize("tone", ["clinging", "relieved", "still", "gentle"])
def test_directed_adapters_can_use_the_same_tone_as_the_face(tone):
    def take(text, instruction, *, tone):
        captures.append((text, instruction, tone))
        return bytes(480)

    def stream(text, instruction, *, tone):
        yield take(text, instruction, tone=tone)

    captures = []
    body = LocalSpeech(text="你說真的嗎？", locale="zh-CN", tone=tone)
    assert list(speech.directed_chunks(stream, body)) == [bytes(480)]
    assert speech.directed_voice(take, body).startswith(b"RIFF")
    voice = speech.STILL_VOICE if tone == "still" else speech.VOICE
    assert captures == [(body.text, voice + speech.DIRECTION[tone], tone)] * 2
    assert ("台湾华语" in captures[0][1]) == (tone != "still")
    assert ("普通话" in captures[0][1]) == (tone == "still")


def test_relationship_directions_preserve_the_spoken_text():
    calls = []

    def render(text, instruction):
        calls.append((text, instruction))
        return bytes(48)

    line = "那我呢？"
    for tone in ("fond", "clinging", "still", "relieved"):
        body = LocalSpeech(text=line, locale="zh-CN", tone=tone)
        assert speech.directed_voice(render, body).startswith(b"RIFF")
        assert calls[-1][0] == line and calls[-1][1].endswith(speech.DIRECTION[tone])
    assert len({note for _, note in calls}) == 4
    assert speech.DELIVERY["still"][2] > speech.DELIVERY["clinging"][2] > speech.DELIVERY["fond"][2]


@pytest.mark.parametrize("raw,spoken", [
    ("你啊......真的嗎？", "你啊，真的嗎？"),
    ("一週年快樂。……你看！", "一週年快樂。你看！"),
    ("可我……？", "可我？"),
    ("我…我沒有。", "我，我沒有。"),
    ("還有 3.5 公里。", "還有 3.5 公里。"),
])
def test_reading_copy_retains_dialogue_and_avoids_double_breaks(raw, spoken):
    body = LocalSpeech(text=raw, locale="zh-CN")
    calls = []
    speech.directed_voice(lambda text, _: calls.append(text) or bytes(480), body)
    assert calls == [spoken] and body.text == raw


def test_soft_breaths_and_release_survive_pause_editing():
    voice = struct.pack("<h", 1800) * 2400
    breath = struct.pack("<h", 80) * 24000
    pause = bytes(48000)
    original = pause + voice + pause + voice + breath + voice + pause
    for tone, gap in (("bright", 22), ("gentle", 30), ("still", 46)):
        edited = speech.ease_pauses(original, tone)
        assert edited == pause + voice + bytes(480 * gap) + voice + breath + voice + pause
    short = voice + bytes(2400) + voice
    assert speech.ease_pauses(short, "bright") == short
    assert speech.ease_pauses(pause, "still") == pause


def test_voice_request_is_closed():
    assert LocalSpeech(text="你好", locale="zh-CN").pitch == 1
    for bad in ({"tone": "<voice>"}, {"rate": 0}, {"pitch": float("nan")}, {"speaker": 2}):
        with pytest.raises(ValueError):
            LocalSpeech(text="你好", locale="zh-CN", **bad)


def test_error_mid_playback_cannot_look_like_success():
    def broken():
        yield bytes(16)
        raise RuntimeError()
    frames = speech.frames(bytes(8), broken())
    assert next(frames) == struct.pack("<I", 8) + bytes(8)
    assert next(frames) == struct.pack("<I", 16) + bytes(16)
    with pytest.raises(RuntimeError):
        next(frames)


def test_disconnect_releases_synthesis():
    lease = BoundedSemaphore(1)
    lease.acquire()
    closed = []

    def produce():
        try:
            yield bytes(10)
            pytest.fail("advanced past disconnect")
        finally:
            closed.append(True)

    chunks = produce()
    stream = LocalStream(next(chunks), chunks, lease, "directed")

    async def abort(event):
        raise RuntimeError("disconnect")

    with pytest.raises(RuntimeError):
        asyncio.run(stream({"type": "http", "asgi": {"spec_version": "2.4"}}, None, abort))
    assert closed and lease.acquire(blocking=False)


@pytest.mark.skipif(os.name != "nt", reason="Local speech is opt-in on Windows")
def test_voice_negotiates_wave_or_frames(tmp_path, monkeypatch):
    monkeypatch.setattr(speech, "installed", lambda: True)
    monkeypatch.setattr(speech, "preload", lambda: None)
    monkeypatch.setattr(speech, "render", lambda body: iter([bytes(5000), bytes(320)]))
    with TestClient(create_app(tmp_path / "db", provider=MockProvider(), local_voice=True)) as client:
        body = dict(text="你還記得這本書？我以為你快忘了。", locale="zh-CN")
        for _ in range(2):
            r = client.post("/v1/speech", json=body, headers={"X-Yining-Frames": "1"})
            assert r.headers["x-yining-voice"] == "kokoro"
            assert r.headers["content-type"] == "application/x-yining-pcm"
            assert r.content == b"".join(speech.frames(bytes(5000), iter([bytes(320)])))
        r = client.post("/v1/speech", json=body)
        with wave.open(io.BytesIO(r.content)) as audio:
            assert audio.getparams()[:4] == (1, 2, 24000, 2660)
        assert r.headers["cache-control"] == "no-store"
        assert client.post("/v1/speech", json=dict(body, rate=8)).status_code == 422


def test_performance_instructions_separate_from_dialogue():
    calls = []

    def perform(line, instruction):
        calls.append((line, instruction))
        return bytes(4800)

    for mood in ("serious", "bright"):
        body = LocalSpeech(text="這個你還記得啊？", locale="zh-CN", tone=mood)
        audio = speech.directed_voice(perform, body)
        assert audio[:4] == b"RIFF"
    assert calls[0][0] == calls[1][0] and calls[0][1] != calls[1][1]
    assert calls[0][0] not in calls[0][1]
    with pytest.raises(ValueError):
        speech.directed_voice(lambda *_: bytes(3), body)


@pytest.mark.skipif(os.name != "nt", reason="Windows voice opt-in")
def test_explicit_performance_voice_and_local_recovery(tmp_path, monkeypatch):
    monkeypatch.delenv("YINING_VOICE_ENGINE", raising=False)
    monkeypatch.setattr(speech, "installed", lambda: True)
    monkeypatch.setattr(speech, "preload", lambda: None)
    monkeypatch.setattr(speech, "render", lambda _: iter([bytes(960)]))
    provider = MockProvider()
    provider.speech_renderer = lambda text, direction: bytes(4800)
    with TestClient(create_app(tmp_path / "db", provider=provider, local_voice=True)) as client:
        line = dict(text="你還記得啊？", locale="zh-CN", tone="curious")
        r = client.post("/v1/speech", json=line)
        assert r.headers["x-yining-voice"] == "directed"
        assert r.headers["content-type"] == "audio/wav"
        provider.speech_renderer = lambda *_: b""
        assert client.post("/v1/speech", json=line).headers["x-yining-voice"] == "kokoro"


def test_directed_stream_sends_before_finishing_and_does_not_replay():
    sent = []
    lease = BoundedSemaphore(1)
    lease.acquire()
    body = LocalSpeech(text="欸，你剛剛說什麼？", locale="zh-CN", tone="curious")

    def produce(text, direction):
        assert text == body.text and direction.endswith(speech.DIRECTION["curious"])
        yield bytes(4098)
        assert sent == [struct.pack("<I", 4096) + bytes(4096), struct.pack("<I", 2) + bytes(2)]
        raise RuntimeError("interrupted")

    async def send(event):
        if event["type"] == "http.response.body":
            sent.append(event["body"])

    chunks = speech.directed_chunks(produce, body)
    stream = LocalStream(next(chunks), chunks, lease, "directed")
    with pytest.raises(RuntimeError, match="interrupted"):
        asyncio.run(stream({"type": "http", "asgi": {"spec_version": "2.4"}}, None, send))
    assert len(sent) == 2 and lease.acquire(blocking=False)


@pytest.mark.parametrize("chunks", [
    [], [b""], [None], [bytes(2), bytes(3)], [bytes(2), bytes(speech.SAMPLE_RATE * 120)],
])
def test_directed_stream_validates_each_chunk_and_total(chunks):
    body = LocalSpeech(text="晚安。", locale="zh-CN")
    with pytest.raises(ValueError):
        list(speech.directed_chunks(lambda *_: iter(chunks), body))


@pytest.mark.skipif(os.name != "nt", reason="Windows voice opt-in")
def test_directed_stream_negotiation_and_pre_audio_fallback(tmp_path, monkeypatch):
    monkeypatch.delenv("YINING_VOICE_ENGINE", raising=False)
    monkeypatch.setattr(speech, "installed", lambda: True)
    monkeypatch.setattr(speech, "preload", lambda: None)
    monkeypatch.setattr(speech, "render", lambda _: iter([bytes(960)]))
    provider = MockProvider()
    provider.speech_streamer = lambda *_: iter([bytes(960), bytes(480)])
    with TestClient(create_app(tmp_path / "db", provider=provider, local_voice=True)) as client:
        body = dict(text="早安。", locale="zh-CN")
        headers = {"X-Yining-Frames": "1"}
        r = client.post("/v1/speech", json=body, headers=headers)
        assert r.headers["x-yining-voice"] == "directed"
        assert r.headers["content-type"] == "application/x-yining-pcm"
        assert r.content == b"".join(speech.frames(bytes(960), iter([bytes(480)])))
        assert client.post("/v1/speech", json=body).content == speech.wav(bytes(1440))
        provider.speech_renderer = lambda *_: bytes(240)
        assert client.post("/v1/speech", json=body).content == speech.wav(bytes(240))
        provider.speech_streamer = lambda *_: iter([])
        r = client.post("/v1/speech", json=body, headers=headers)
        assert r.headers["x-yining-voice"] == "kokoro"


@pytest.mark.skipif(os.name != "nt", reason="Windows voice opt-in")
@pytest.mark.parametrize("framed", [True, False])
def test_required_voice_reports_outage_and_recovers_without_changing_speaker(tmp_path, monkeypatch, framed):
    monkeypatch.delenv("YINING_VOICE_ENGINE", raising=False)
    monkeypatch.setattr(speech, "installed", lambda: True)
    monkeypatch.setattr(speech, "preload", lambda: pytest.fail("unexpected offline preload"))
    monkeypatch.setattr(speech, "render", lambda _: pytest.fail("unexpected voice substitution"))
    provider = MockProvider()
    provider.require_directed_voice = True
    provider.speech_streamer = lambda *_: iter([])
    with TestClient(create_app(tmp_path / "db", provider=provider, local_voice=True)) as client:
        body = dict(text="早安。", locale="zh-CN", tone="still")
        headers = {"X-Yining-Frames": "1"} if framed else {}
        r = client.post("/v1/speech", json=body, headers=headers)
        assert r.status_code == 503 and r.json()["detail"] == "directed_voice_unavailable"

        def disconnected(*args):
            raise httpx.ReadTimeout("upstream timeout")

        provider.speech_streamer = disconnected
        r = client.post("/v1/speech", json=body, headers=headers)
        assert r.status_code == 503 and r.json()["detail"] == "directed_voice_unavailable"
        provider.speech_streamer = lambda *_: iter([bytes(960)])
        r = client.post("/v1/speech", json=body, headers=headers)
        assert r.status_code == 200 and r.headers["x-yining-voice"] == "directed"


@pytest.mark.parametrize("tail", ["」", "’", "）", "……」\n", "。 🐾"])
def test_no_punctuation_only_tail_is_sent_to_the_local_voice(tail):
    text = "今晚想一起走走嗎？"
    chunks = list(speech.phrases(text + tail))
    assert len(chunks) == 1 and chunks[0].startswith(text)
    assert list(speech.phrases(text + tail + "等等！"))[-1].endswith("等等！")
    assert list(speech.phrases(tail)) == []
