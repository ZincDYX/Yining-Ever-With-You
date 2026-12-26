"""Check the local voice contract without model downloads, personal audio or a GPU."""
import base64
import io
import json
import sys
import wave
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from yining_agent.api import create_app
from yining_agent.contracts import ROOT
from yining_agent.providers import ChatProvider

sys.path.insert(0, str(ROOT / "scripts"))
import qing_voice as qing
import qing_worker as worker


@pytest.mark.parametrize("available,major,free,expected", [
    (False, 0, 0, "cpu"), (True, 7, 16, "cpu"), (True, 8, 5, "cpu"), (True, 9, 6, "cuda"),
])
def test_single_device_selection(available, major, free, expected):
    cuda = SimpleNamespace(is_available=lambda: available,
                           get_device_capability=lambda i: (major, 0),
                           mem_get_info=lambda i: (free * 1024**3, 16 * 1024**3))
    assert worker.device_for(SimpleNamespace(cuda=cuda)) == expected


def test_original_synthetic_references_and_delivery():
    assert [worker.performance_seed(t) for t in ("gentle", "clinging", "relieved", "still")] == [
        119, 712, 88, 33]
    refs = worker.references()
    assert set(refs) == {"day", "still"}
    for path in refs.values():
        with wave.open(path) as audio:
            assert audio.getparams()[:3] == (1, 2, 24000)
    warm, spoken = worker.performance("真的嗎？", "只读台词。放松", False)
    cold, flat = worker.performance("真的嗎？", "只读台词。克制", True)
    assert warm["text"] == "真的嗎？" and cold["text"] == "真的嗎。"
    assert "台灣" in spoken and "克制" in flat and "台灣" not in flat


def test_installer_and_voice_do_not_inherit_chat_credentials(monkeypatch):
    private = {"YINING_BASE_URL", "YINING_API_KEY", "OPENAI_API_KEY", "HF_TOKEN", "PYTHONPATH"}
    for key in private:
        monkeypatch.setenv(key, "unused")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "2,3")
    env = qing.worker_env()
    assert not private.intersection(env)
    assert env["CUDA_VISIBLE_DEVICES"] == "2" and env["HF_HUB_OFFLINE"] == "1"

    def popen(command, **options):
        assert not private.intersection(options["env"])
        assert "HF_HUB_OFFLINE" not in options["env"]
        assert not any("unused" in arg for arg in command)
        output = io.BytesIO(b"installer detail\nQING cpu\r\nQING weights\n")
        return nullcontext(SimpleNamespace(stdout=output, returncode=0))

    monkeypatch.setattr(qing.subprocess, "Popen", popen)
    monkeypatch.setattr(qing, "installed", lambda: True)
    status = []
    qing.install(status.append)
    assert status == [qing.INSTALL_STATUS[b"QING cpu"], qing.INSTALL_STATUS[b"QING weights"]]


def pipe(*frames):
    lines = [dict(ready="cuda"), *frames]
    return SimpleNamespace(stdin=io.BytesIO(), poll=lambda: None, terminate=lambda: None,
                           wait=lambda timeout: 0,
                           stdout=io.BytesIO(b"".join(json.dumps(x).encode() + b"\n" for x in lines)))


def chunk(data):
    return dict(audio=base64.b64encode(data).decode())


def test_interruption_discards_old_audio_and_preserves_tone(monkeypatch):
    proc = pipe(chunk(b"aa"), chunk(b"bb"), dict(done=True), chunk(b"cc"), dict(done=True))
    monkeypatch.setattr(qing, "spawn", lambda: proc)
    voice = qing.QingVoice()
    try:
        voice.start()
        reply = voice.stream("有人嗎？", "")
        assert next(reply) == b"aa"
        reply.close()
        assert list(voice.stream("你說呢？", "", tone="still")) == [b"cc"]
        first, second = map(json.loads, proc.stdin.getvalue().splitlines())
        assert first["tone"] == "gentle" and second["tone"] == "still" and second["text"] == "你说呢？"
    finally:
        voice.stop()


def test_missing_voice_never_switches_to_default(tmp_path, monkeypatch):
    monkeypatch.delenv("YINING_VOICE_ENGINE", raising=False)
    proc = pipe(dict(error="unavailable"), chunk(b"aa"), dict(done=True))
    monkeypatch.setattr(qing, "spawn", lambda: proc)
    monkeypatch.setattr(qing.speech, "installed", lambda: True)
    provider = ChatProvider("http://127.0.0.1:8000/v1", "local")
    voice = qing.QingVoice()
    voice.attach(provider)
    try:
        with TestClient(create_app(tmp_path / "test.db", provider=provider, local_voice=True)) as app:
            result = app.post("/v1/speech", json=dict(text="你好", locale="zh-CN"),
                              headers={"X-Yining-Frames": "1"})
            assert result.status_code == 503
            assert result.json()["detail"] == "directed_voice_unavailable"
            retry = app.post("/v1/speech", json=dict(text="在嗎", locale="zh-CN"))
            assert retry.status_code == 200 and retry.headers["x-yining-voice"] == "directed"
    finally:
        voice.stop()
