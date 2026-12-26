"""Synthetic audio and isolated loopback handlers. No microphone or cloud credentials."""
import importlib.util
import io
import struct
import sys
import wave
from contextlib import contextmanager
from http.server import HTTPServer
from threading import Thread
from types import SimpleNamespace

import httpx
import pytest

from yining_agent.contracts import ROOT


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    instance = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(instance)
    return instance


@contextmanager
def serve(handler):
    with HTTPServer(("127.0.0.1", 0), handler) as server:
        task = Thread(target=server.serve_forever, kwargs=dict(poll_interval=.025), daemon=True)
        task.start()
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False) as client:
                yield server, client
        finally:
            server.shutdown()
            task.join(timeout=3)


@pytest.mark.parametrize("amplitude,expected", [(0, ""), (2400, "好")])
def test_only_an_audible_empty_final_pass_can_request_a_retry(amplitude, expected):
    asr = module("yining_asr")
    calls = []

    def decode(audio, **options):
        calls.append(options["vad_filter"])
        assert audio.read(4) == b"RIFF"
        if options["vad_filter"]:
            return [], None
        return [SimpleNamespace(text="好", no_speech_prob=.08, avg_logprob=-.2),
                SimpleNamespace(text="幻覺", no_speech_prob=.96, avg_logprob=-1.9)], None

    audio = io.BytesIO()
    with wave.open(audio, "wb") as clip:
        clip.setparams((1, 2, 16000, 0, "NONE", ""))
        clip.writeframes(struct.pack("<hh", amplitude, -amplitude) * 6000)
    recognizer = SimpleNamespace(transcribe=decode)
    audio.seek(0)
    assert asr.recognize(recognizer, audio, partial=True) == ""
    audio.seek(0)
    assert asr.recognize(recognizer, audio) == expected
    assert calls == ([True, True, False] if amplitude else [True, True])


def test_busy_recognizer_skips_stale_preview():
    handler = module("yining_asr").SpeechHandler
    with serve(handler) as (_, client), handler.decoder:
        headers = {"X-Yining-ASR": "1", "X-Yining-Partial": "1", "Content-Type": "audio/wav"}
        assert client.post("/transcribe", headers=headers, content=b"pending").json() == {"text": ""}


def test_stream_transport_passes_utterance_id_and_keeps_legacy_clients():
    handler = module("yining_asr").SpeechHandler
    calls = []

    def decode(clip, uid, partial):
        calls.append((clip.read(), uid, partial))
        return "我還在聽"

    with serve(handler) as (server, client):
        server.streaming = SimpleNamespace(transcribe=decode)
        assert client.get("/health").json()["model"] == "zipformer-zh"
        path = "/transcribe"
        headers = {"X-Yining-ASR": "1", "Content-Type": "audio/wav"}
        assert client.post(path, headers=headers, content=b"a").status_code == 200
        headers.update({"X-Yining-Utterance": "bad", "X-Yining-Partial": "1"})
        assert client.post(path, headers=headers, content=b"bad").status_code == 400
        headers["X-Yining-Utterance"] = "a" * 32
        assert client.post(path, headers=headers, content=b"b").json()["text"] == "我還在聽"
        assert calls == [(b"a", "", False), (b"b", "a" * 32, True)]


def test_incremental_pcm_delivery_skipped_preview_and_release(monkeypatch):
    pytest.importorskip("numpy")
    streaming = module("mandarin_stream")
    clock = [1.]
    monkeypatch.setattr(streaming, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    streams = []

    class Stream:
        def __init__(self):
            streams.append(self)
            self.sizes = []
            self.finished = False

        def accept_waveform(self, rate, samples):
            assert rate == 16000 and not self.finished
            self.sizes.append(len(samples))

        def input_finished(self):
            self.finished = True

    decoder = streaming.MandarinStream(SimpleNamespace(
        create_stream=Stream, is_ready=lambda stream: False, get_result=lambda stream: ""))

    def deliver(frames, identity="a", partial=True):
        clip = io.BytesIO()
        with wave.open(clip, "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", ""))
            audio.writeframes(bytes(frames * 2))
        clip.seek(0)
        decoder.transcribe(clip, identity, partial)

    deliver(4000)
    deliver(4000)
    deliver(17000)
    deliver(17000, partial=False)
    assert len(streams) == 1 and streams[0].finished
    assert streams[0].sizes == [3200, 4000, 13000, 8000]
    deliver(5000)
    deliver(6000, "b")
    deliver(4000, "b")
    clock[0] += 30
    decoder.expire()
    deliver(9000, "b", False)
    deliver(9000, "")
    deliver(10000, "", False)
    assert [s.sizes[1] for s in streams[1:]] == [5000, 6000, 4000, 9000, 9000, 10000]


def test_microphone_transport():
    beams = []

    def decode(audio, **options):
        assert options["language"] == "zh" and options["vad_filter"]
        assert options["temperature"] == 0.0
        beams.append(options["beam_size"])
        assert not options["condition_on_previous_text"]
        return [SimpleNamespace(text=audio.read().decode())], None

    with serve(module("yining_asr").SpeechHandler) as (server, client):
        server.model = SimpleNamespace(transcribe=decode)
        assert client.get("/health").json()["service"] == "yining-asr"
        path = "/transcribe"
        headers = {"X-Yining-ASR": "1", "Content-Type": "audio/wav"}
        assert client.post(path, content=b"0").status_code == 403
        assert client.post(path, headers=dict(headers, Origin="null"), content=b"0").status_code == 403
        assert client.post(path, headers=headers, content=b"").status_code == 400
        assert client.post(path, headers={"X-Yining-ASR": "1"}, content=b"bad").status_code == 400
        assert client.post(path, headers=headers, content=b" ").json() == {"text": ""}
        preview = dict(headers, **{"X-Yining-Partial": "1"})
        assert client.post(path, headers=preview, content="你").json() == {"text": "你"}
        assert client.post(path, headers=headers, content="你好").json() == {"text": "你好"}
        assert beams == [3, 1, 3]


@pytest.mark.parametrize("interrupted", [True, False])
def test_pcm_requires_a_complete_stream(monkeypatch, interrupted):
    class Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def raise_for_status(self):
            pass

        def iter_content(self, chunk_size):
            yield b"abcd"
            if interrupted:
                raise OSError("upstream closed")

    def post(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        assert b"&lt;" in kwargs["data"]
        return Response()

    monkeypatch.setitem(sys.modules, "requests", SimpleNamespace(RequestException=OSError))
    with serve(module("yining_tts").TtsHandler) as (server, client):
        server.session = SimpleNamespace(post=post)
        server.url = server.key = "fixture"
        result = client.post("/synthesize-stream", headers={"X-Yining-Frames": "1"}, json={"text": "<test>"})
        assert result.headers["content-type"] == "application/x-yining-pcm"
        assert result.content == struct.pack("<I", 4) + b"abcd" + (b"" if interrupted else bytes(4))


def test_services_reject_an_unrelated_listener():
    services = module("local_services")
    manager = services.Services()
    with serve(module("yining_asr").SpeechHandler) as (server, client):
        with pytest.raises(services.ServiceError):
            manager.ensure(server.server_port, "health", lambda data: False, [], {}, "unreachable")
        manager.stop()
        assert not manager.children and client.get("/health").status_code == 200
