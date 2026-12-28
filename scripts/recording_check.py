"""Opt-in Windows recording checks. No save access or microphone capture."""
import asyncio
import ctypes
from difflib import SequenceMatcher
from pathlib import Path
import socket
from time import monotonic
from typing import NamedTuple

import httpx
from opencc import OpenCC

import model_session as local
import qing_voice as qing
from qing_worker import TRANSCRIPT, references
from yining_agent import speech
from yining_agent.api import LocalSpeech


class Check(NamedTuple):
    ok: bool
    detail: str


def build_present(player):
    files = (player, player.parent / "UnityPlayer.dll", player.parent / "Yining_Data/globalgamemanagers")
    return all(path.is_file() for path in files)


def client(player, scripts):
    """Check actual build artifacts. Source timestamps only warrant a warning."""
    stamp = player.parent / "Yining_Data/globalgamemanagers"
    if not build_present(player):
        return Check(False, r"客户端不完整。运行 .\scripts\unity.ps1 build")
    built = stamp.stat().st_mtime
    if any(p.stat().st_mtime > built for p in scripts.rglob("*.cs")):
        return Check(False, r"脚本比游戏新，可能仍在用旧版。建议运行 .\scripts\unity.ps1 build")
    return Check(True, "已找到 Windows 构建，尚未启动游戏")


def agent_port():
    """Try a local bind without listening or sending anything to another process."""
    try:
        with socket.socket() as sock:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", 8765))
    except OSError:
        return Check(False, "无法使用 8765 端口。请先在旧启动器中停止服务")
    return Check(True, "8765 端口可用")


def devices(mic, audio):
    winmm = ctypes.WinDLL("winmm")
    inputs, outputs = winmm.waveInGetNumDevs(), winmm.waveOutGetNumDevs()
    if mic and not inputs:
        return Check(False, "未找到输入设备。请检查麦克风连接和 Windows 录音设置")
    if audio and not outputs:
        return Check(False, "未找到输出设备。请检查耳机和 Windows 声音设置")
    return Check(True, f"检测到 {inputs} 个输入、{outputs} 个输出设备。未测试麦克风权限")


def dialogue(services, provider):
    services.model(provider)
    ok, detail = asyncio.run(local.probe(provider))
    if ok and not provider.episodes:
        return Check(False, detail + "。当前为兼容模式，完整演示请选择流式对话 SSE")
    return Check(ok, detail)


def recognition(services, mic, *, metrics=None):
    if not mic:
        return Check(False, "未勾选 V 语音输入，仅可打字")
    services.speech()
    # Only the hash-verified synthetic reference is sent to the local ASR.
    sample = Path(references()["day"]).read_bytes()
    started = monotonic()
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=10) as http:
        response = http.post("http://127.0.0.1:8766/transcribe", content=sample,
                             headers={"X-Yining-ASR": "1", "Content-Type": "audio/wav"})
        response.raise_for_status()
        text = response.json()["text"]
    elapsed = monotonic() - started
    if metrics is not None:
        metrics["recognition_ms"] = round(elapsed * 1000)
    convert = OpenCC("t2s")

    def clean(line):
        return "".join(c for c in convert.convert(line) if c.isalnum())

    # Reject unrelated or empty output. This smoke check is not a word error rate.
    if not isinstance(text, str) or len(text) > 200 or SequenceMatcher(
            None, clean(TRANSCRIPT), clean(text)).ratio() < .65:
        return Check(False, "样音转写偏差较大。请检查语音识别模型并在游戏内复核")
    return Check(True, f"本机合成样音已转写，用时 {elapsed:.2f} 秒")


def _sample(chunks):
    started = monotonic()
    first = next(chunks)
    latency = monotonic() - started
    pcm = first + b"".join(chunks)
    if not any(abs(x) > 128 for x in memoryview(pcm).cast("h")):
        raise ValueError("silent_audio")
    return speech.wav(pcm), latency


def output(selected, voice, provider, *, metrics=None):
    if selected == qing.SILENT:
        return Check(False, "仅字幕模式已开启，没有语音输出")
    if selected == qing.AZURE:
        return Check(False, "未测试外部语音代理，请在游戏内另行试听")
    import winsound
    body = LocalSpeech(text="你來啦，先坐一下。", locale="zh-CN")
    if selected == qing.QING:
        voice.attach(provider)
        audio, elapsed = _sample(speech.directed_chunks(voice.stream, body))
        label = voice.label
    elif speech.installed():
        audio, elapsed = _sample(speech.render(body))
        label = "Kokoro 本地默认"
    else:
        started = monotonic()
        audio = speech.windows_voice(body)
        elapsed = monotonic() - started
        label = "Windows 备用语音"
    if metrics is not None:
        metrics["first_pcm_ms"] = round(elapsed * 1000)
        if selected == qing.QING:
            metrics["device"] = "cuda" if voice.device == "cuda" else "cpu"
        elif selected == qing.STANDARD:
            metrics["device"] = "kokoro" if speech.installed() else "windows"
    started = monotonic()
    winsound.PlaySound(audio, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
    if metrics is not None:
        metrics["sample_play_ms"] = round((monotonic() - started) * 1000)
    timely = elapsed < 2 and (selected != qing.QING or voice.device == "cuda")
    return Check(timely, f"{label}，首块合成 {elapsed:.2f} 秒，请确认听到声音")


def run(services, provider, voice, selected, mic, progress):
    """Each failed stage has local guidance; never include raw errors or URLs."""
    results = []

    def check(title, operation, failure):
        progress(f"正在检查{title}…")
        try:
            ok, detail = operation()
        except Exception:
            ok, detail = False, failure
        results.append(Check(ok, f"{title} · {detail}"))

    scripts = local.ROOT / "unity/Yining-Ever-With-You/Assets/Scripts"
    check("客户端", lambda: client(local.PLAYER, scripts), "请核对 Windows 构建文件")
    check("本机 Agent", agent_port, "请检查 8765 端口")
    check("设备", lambda: devices(mic, selected != qing.SILENT), "请在 Windows 声音设置检查设备")
    check("对话模型", lambda: dialogue(services, provider), "请检查模型参数并重新测试连接")
    check("语音识别", lambda: recognition(services, mic), r"检查 8766 端口，重跑 .\scripts\setup-voice.ps1")
    hint = ("请安装并试听晴，检查显卡、内存和播放设备" if selected == qing.QING else
            r"检查播放设备或运行 .\scripts\setup-speech.ps1")
    check("语音播放", lambda: output(selected, voice, provider), hint)
    results.append(Check(provider.notes, "已授权跨约会生活摘录" if provider.notes else
                         "未授权生活摘录。展示人物、物品或计划记忆前请勾选跨约会记忆"))
    return results
