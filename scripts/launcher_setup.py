"""Plan optional installs before starting a local game. No model settings here."""
import os
import subprocess

import local_services
import mandarin_stream
import model_session as local
import qing_voice as qing
import recording_check

BUILD = "构建 Windows 客户端"
ASR = "安装中文语音输入"
VOICE = "安装以宁原声「晴」"
HELP = {
    BUILD: "请确保已安装并激活 Unity 6000.7.0f1 和 Windows 构建模块，关闭游戏和编辑器。",
    ASR: "下载本机识别环境及中文模型（模型约 127 MiB）。",
    VOICE: "下载 Qwen3-TTS 1.7B（约 4.54 GB）和本地依赖，请留出约 15 GB。"
           "显卡不满足要求时使用 CPU，整句合成可能较慢。",
}


def build_status():
    return recording_check.client(local.PLAYER, local.ROOT / "unity/Yining-Ever-With-You/Assets/Scripts")


def recognition_mode():
    # A failed pip install also leaves a runnable python.exe behind.
    exe = local_services.ASR
    if not exe.is_file():
        return None
    packages = exe.parent.parent / "Lib/site-packages"
    if mandarin_stream.installed():
        return "中文流式" if (packages / "sherpa_onnx/__init__.py").is_file() else None
    if (packages / "faster_whisper/__init__.py").is_file():
        return "Whisper 兼容"
    return None


def missing(selected, mic):
    tasks = []
    if not recording_check.build_present(local.PLAYER):
        tasks.append(BUILD)
    if mic and not recognition_mode():
        tasks.append(ASR)
    if selected == qing.QING and not qing.installed():
        tasks.append(VOICE)
    return tasks


def describe(tasks):
    return "\n\n".join(f"{task}\n{HELP[task]}" for task in tasks)


def status():
    player = ("未构建" if not recording_check.build_present(local.PLAYER) else
              "可用" if build_status().ok else "建议更新")
    recognition = recognition_mode() or "待安装"
    voice = "已安装" if qing.installed() else "未安装"
    return f"客户端 {player}    ·    麦克风 {recognition}    ·    晴 {voice}"


def _powershell(script, *args):
    # Do not pass the launcher's model, cloud settings or keys to child processes.
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("YINING_", "OPENAI_", "AZURE_", "DEEPSEEK_", "HF_TOKEN"))}
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
               str(local.ROOT / "scripts" / script), *args]
    try:
        result = subprocess.run(command, cwd=local.ROOT, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return result.returncode == 0
    except OSError:
        return False


def prepare(tasks, progress):
    """Run only user-approved tasks. No implicit voice or input changes on failure."""
    for task in tasks:
        progress(f"正在{task}，首次准备需要一些时间…")
        if task == BUILD:
            if not _powershell("unity.ps1", "build") or not recording_check.build_present(local.PLAYER):
                raise local_services.ServiceError(
                    "构建失败。请关闭游戏和编辑器，检查 Unity 6000.7.0f1、授权和 Windows 构建模块。"
                    r"非默认路径请设置 UNITY_EDITOR，再运行 .\scripts\unity.ps1 build 查看详情。")
        elif task == ASR:
            python = str(local.ROOT / ".venv/Scripts/python.exe")
            if not _powershell("setup-voice.ps1", "-Python", python) or not recognition_mode():
                raise local_services.ServiceError(
                    r"识别环境安装失败。请检查网络，重试 .\scripts\setup-voice.ps1，或取消麦克风选项用 T 输入。")
        elif task == VOICE:
            qing.install(progress)
        else:
            raise ValueError("Unknown setup task")
