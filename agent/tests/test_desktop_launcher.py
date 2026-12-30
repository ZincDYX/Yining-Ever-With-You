"""No network, model calls, Unity builds, microphone access or user settings."""

import hashlib
import io
import json
import sys
import tarfile
from types import SimpleNamespace

import pytest

from yining_agent.contracts import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import install_mandarin
import launcher_setup as setup
import model_window as launcher
import qing_voice as voice


def test_prepare_only_missing_selected_components(tmp_path, monkeypatch):
    monkeypatch.setattr(setup.local, "PLAYER", tmp_path / "Yining.exe")
    monkeypatch.setattr(setup.local_services, "ASR", tmp_path / "asr.exe")
    monkeypatch.setattr(voice, "installed", lambda: False)
    assert setup.missing(voice.QING, True) == [setup.BUILD, setup.ASR, setup.VOICE]
    assert setup.missing(voice.SILENT, False) == [setup.BUILD]
    monkeypatch.setattr(setup.recording_check, "build_present", lambda _: True)
    setup.local_services.ASR.touch()
    assert setup.missing(voice.STANDARD, True) == [setup.ASR]
    monkeypatch.setattr(setup, "recognition_mode", lambda: "中文流式")
    assert setup.missing(voice.STANDARD, True) == []
    assert setup.missing(voice.QING, False) == [setup.VOICE]
    called = []
    monkeypatch.setattr(setup, "_powershell", lambda *args: called.append(args) or False)
    monkeypatch.setattr(voice, "install", lambda _: pytest.fail("Continued after build failure"))
    with pytest.raises(setup.local_services.ServiceError, match="Unity"):
        setup.prepare([setup.BUILD, setup.VOICE], lambda _: None)
    assert called == [("unity.ps1", "build")]


def test_prep_process_does_not_get_model_settings(monkeypatch):
    monkeypatch.setenv("YINING_MODEL", "test")
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    monkeypatch.setenv("YINING_BUILD_PREVIEW", "1")
    monkeypatch.setenv("UNITY_EDITOR", "editor")

    def run(command, *, env, **kwargs):
        assert command[-1] == "build" and env["UNITY_EDITOR"] == "editor"
        assert not any(k.upper().startswith(("OPENAI_", "YINING_")) for k in env)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(setup.subprocess, "run", run)
    assert setup._powershell("unity.ps1", "build")


def test_display_switch_drops_incompatible_flags():
    args = ["--xr", "--room-scale-only"]
    assert launcher.game_flags("PCVR", True, voice.QING, args) == [
        "--xr", "--room-scale-only", "--whisper", "--local-voice"]
    assert launcher.game_flags("桌面", False, voice.SILENT, args) == ["--no-mic", "--subtitles"]
    assert launcher.game_flags("模拟射线", True, voice.AZURE, args) == [
        "--xr-sim", "--whisper", "--azure-voice"]


def test_mandarin_download_keeps_hash_check_on_python_310(tmp_path, monkeypatch):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:bz2") as archive:
        for name in install_mandarin.FILES:
            info = tarfile.TarInfo(f"{install_mandarin.MODEL}/{name}")
            info.size = 2
            archive.addfile(info, io.BytesIO(b"ok"))
    destination = tmp_path / "recognizer"
    monkeypatch.setattr(install_mandarin, "DIRECTORY", destination)
    monkeypatch.setattr(install_mandarin, "installed", lambda: False)
    monkeypatch.setattr(install_mandarin.urllib.request, "urlopen",
                        lambda *args, **kwargs: io.BytesIO(data.getvalue()))
    monkeypatch.delattr(hashlib, "file_digest", raising=False)
    with pytest.raises(ValueError, match="SHA-256"):
        install_mandarin.install()
    assert not destination.exists()
    monkeypatch.setattr(install_mandarin, "SHA256", hashlib.sha256(data.getvalue()).hexdigest())
    install_mandarin.install()
    assert all((destination / name).read_bytes() == b"ok" for name in install_mandarin.FILES)


@pytest.fixture(scope="module")
def tk_root():
    try:
        root = launcher.tk.Tk()
    except launcher.tk.TclError as exc:
        if "display" not in str(exc).lower():
            raise
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        yield root
    finally:
        root.destroy()


@pytest.fixture
def window(tmp_path, monkeypatch, tk_root):
    monkeypatch.setattr(launcher.local, "PROFILE", tmp_path / "absent")
    monkeypatch.setattr(launcher.local, "PLAYER", tmp_path / "Yining.exe")
    monkeypatch.setattr(launcher.local_services, "ASR", tmp_path / "asr.exe")
    monkeypatch.setattr(voice, "installed", lambda: False)
    dialog = launcher.tk.Toplevel(tk_root)
    dialog.withdraw()
    monkeypatch.setattr(dialog, "after", lambda *_: None)
    try:
        yield launcher.Window(dialog, restore=False)
    finally:
        dialog.destroy()


def test_missing_model_still_generates_report_and_live_export_keeps_session(window, monkeypatch):
    assert window.output.get() == "流式对话 SSE"
    assert window.voice.get() == voice.QING and window.mic.get()
    assert not window.notes.get() and not window.save.get()
    reports = []
    diag = SimpleNamespace(run=lambda *args: reports.append(args[1]) or "report",
                           export_recent=lambda: "export")
    monkeypatch.setitem(sys.modules, "diagnostics", diag)
    monkeypatch.setattr(launcher.messagebox, "askokcancel", lambda *args, **kwargs: True)
    results = []
    monkeypatch.setattr(window, "background", lambda fn, *args: results.append(fn()))
    window.diagnose()
    assert results == [(None, "report")] and reports == [None]
    window.model.set("Chat")
    window.key.set("example")
    window.save.set(True)
    window.diagnose()
    assert reports[-1].episodes and not launcher.local.PROFILE.exists()
    window.base.set("https://example.invalid/v1")
    assert not window.key.get()
    window.session = object()
    window.lock(False)
    assert window.export_btn.cget("state") == "normal"
    window.export()
    assert results[-1] == (window.session, "export")


def test_cancel_first_launch_does_not_install_or_start(window, monkeypatch):
    monkeypatch.setattr(launcher.recording_check, "agent_port", lambda: SimpleNamespace(ok=True))
    window.model.set("Chat")
    window.key.set("example")
    notices = []
    monkeypatch.setattr(launcher.messagebox, "askokcancel", lambda title, text, **_: notices.append(text))
    monkeypatch.setattr(window, "background", lambda *args: pytest.fail("Unexpected launch"))
    window.start()
    assert all(task in notices[0] for task in (setup.BUILD, setup.ASR, setup.VOICE))
    assert "example" not in notices[0]


def test_queued_diagnostic_runs_offline_with_no_settings(window, tmp_path, monkeypatch):
    monkeypatch.setattr(launcher.local, "ROOT", tmp_path)
    monkeypatch.setattr(launcher.recording_check, "agent_port", lambda: (True, "ok"))
    monkeypatch.setattr(launcher.recording_check, "devices", lambda *_: (True, "ok"))
    monkeypatch.setattr(launcher.messagebox, "askokcancel", lambda *_, **kwargs: True)
    shown = []
    monkeypatch.setattr(launcher.messagebox, "askyesno", lambda title, text, **_: shown.append(text))
    window.voice.set(voice.SILENT)
    window.mic.set(False)
    window.diagnose()
    assert window.busy
    result = window.queue.get(timeout=10)
    window.queue.put(result)
    window.poll()
    assert not window.busy
    report, = (tmp_path / "runtime/diagnostics").glob("*.json")
    assert report.name in shown[0]
    assert json.loads(report.read_text(encoding="utf8"))["configuration"] == {"valid": False}
    session = window.session = object()
    window.launch_message = "active game"
    window.export()
    window.queue.put(window.queue.get(timeout=10))
    window.poll()
    assert window.session is session and window.launch_message == "active game"
    assert len(shown) == 2 and shown[1] != shown[0]


@pytest.mark.parametrize("device,flag", [("cuda", "--qing"), ("cpu", "--qing-cpu")])
def test_confirmed_start_prepares_before_services_without_changing_voice(window, monkeypatch, device, flag):
    calls = []
    monkeypatch.setattr(window, "background", lambda fn, *_: fn())
    monkeypatch.setattr(launcher, "latest_turn", lambda _: (None, ""))
    monkeypatch.setattr(launcher.recording_check, "agent_port", lambda: SimpleNamespace(ok=True))
    monkeypatch.setattr(launcher.messagebox, "askokcancel", lambda *args, **kwargs: True)
    monkeypatch.setattr(setup, "prepare", lambda tasks, _: calls.extend(tasks))
    window.qing.device = device
    monkeypatch.setattr(window.qing, "attach", lambda _: calls.append("qing"))
    monkeypatch.setattr(window.services, "model", lambda _: calls.append("model"))
    monkeypatch.setattr(window.services, "speech", lambda: calls.append("asr"))
    session = SimpleNamespace(start=lambda: calls.append("service"))
    monkeypatch.setattr(launcher.local, "Session", lambda *args, **kwargs: session)
    monkeypatch.setattr(launcher.local, "play", lambda flags: calls.append(flags))
    window.model.set("Test")
    window.key.set("example")
    window.start()
    assert calls == [setup.BUILD, setup.ASR, setup.VOICE, "qing", "model", "asr", "service",
                     ["--whisper", "--local-voice", flag]]


@pytest.mark.parametrize("runtime", ["grounded", "continuity"])
def test_grounded_launch_is_explicit_and_keeps_the_selected_connection(window, monkeypatch, runtime):
    for key in ("YINING_AGENT_RUNTIME", "YINING_LIVE_FORMAT", "YINING_STREAM_REVIEWS"):
        monkeypatch.setenv(key, "")
    launcher.configure_runtime([])
    assert not launcher.grounded_mode()
    launcher.configure_runtime(["--" + runtime])
    assert launcher.os.getenv("YINING_AGENT_RUNTIME") == runtime
    assert launcher.grounded_mode()
    window.base.set("http://127.0.0.1:1234/v1")
    window.model.set("local-test")
    window.output.set("严格 JSON Schema")
    assert window.configure(persist=False) is None
    window.output.set("流式对话 SSE")
    provider = window.configure(persist=False)
    assert provider.episodes and provider.live_format == "json_schema"
    assert not provider.notes and not window.save.get() and provider.model == "local-test"
    assert launcher.os.getenv("YINING_STREAM_REVIEWS") == "1"
