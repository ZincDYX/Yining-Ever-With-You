"""No network, models, microphone, GPU or playback needed."""
import os
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from yining_agent.contracts import ROOT


@pytest.fixture
def checks(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import recording_check
    return recording_check


def test_launcher_distinguishes_stale_incomplete_and_fresh_builds(tmp_path, checks):
    player = tmp_path / "Yining.exe"
    player.touch()
    assert not checks.client(player, tmp_path).ok
    (tmp_path / "UnityPlayer.dll").touch()
    stamp = tmp_path / "Yining_Data/globalgamemanagers"
    stamp.parent.mkdir()
    stamp.touch()
    source = tmp_path / "Input.cs"
    source.touch()
    os.utime(stamp, (1_700_000_000, 1_700_000_000))
    assert not checks.client(player, tmp_path).ok
    os.utime(source, (1_600_000_000, 1_600_000_000))
    assert checks.client(player, tmp_path).ok


@pytest.mark.parametrize("text,expected", [
    ("你干嘛这样看我啦我只是想说陪你走回去啊", True),
    ("", False), ("无关内容", False), (None, False),
])
def test_check_uses_only_verified_local_sample(checks, monkeypatch, text, expected):
    def post(url, *, content, headers):
        assert url == "http://127.0.0.1:8766/transcribe"
        assert headers["X-Yining-ASR"] == "1"
        assert content == (ROOT / "config/voice/qing/day.wav").read_bytes()
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: dict(text=text))

    def create(**kwargs):
        assert not kwargs["trust_env"] and not kwargs["follow_redirects"]
        return nullcontext(SimpleNamespace(post=post))

    monkeypatch.setattr(checks.httpx, "Client", create)
    result = checks.recognition(SimpleNamespace(speech=lambda: None), True)
    assert result.ok is expected
    assert "无关内容" not in result.detail


def test_one_failure_does_not_hide_other_results_or_echo_secrets(checks, monkeypatch):
    def broken(*args):
        raise OSError("private diagnostic")

    progress = []
    monkeypatch.setattr(checks, "dialogue", broken)
    monkeypatch.setattr(checks, "agent_port", lambda: checks.Check(True, "ok"))
    monkeypatch.setattr(checks, "devices", lambda *args: checks.Check(True, "ok"))
    result = checks.run(None, SimpleNamespace(notes=False), None, checks.qing.SILENT, False, progress.append)
    assert len(result) == 7
    assert [item.ok for item in result[1:]] == [True, True, False, False, False, False]
    assert "private diagnostic" not in str(result) + str(progress)


def test_reject_silent_voice_test(checks):
    with pytest.raises(ValueError, match="silent_audio"):
        checks._sample(iter([bytes(512)]))
    audio, elapsed = checks._sample(iter([bytes(512), b"\x00\x20" * 256]))
    assert audio.startswith(b"RIFF") and elapsed >= 0


def test_port_probe_never_starts_a_listener_or_stops_another_process(checks, monkeypatch):
    def conflict(address):
        assert address == ("127.0.0.1", 8765)
        raise OSError("private diagnostic")

    sock = SimpleNamespace(setsockopt=lambda *args: None, bind=conflict)
    monkeypatch.setattr(checks.socket, "socket", lambda: nullcontext(sock))
    report = checks.agent_port()
    assert not report.ok and "8765" in report.detail and "private" not in report.detail


@pytest.mark.parametrize("episodes", [False, True])
def test_probe_warns_when_compatibility_mode_cannot_exercise_full_runtime(checks, monkeypatch, episodes):
    async def probe(_):
        return True, "通过"

    monkeypatch.setattr(checks.local, "probe", probe)
    result = checks.dialogue(SimpleNamespace(model=lambda provider: None), SimpleNamespace(episodes=episodes))
    assert result.ok is episodes
