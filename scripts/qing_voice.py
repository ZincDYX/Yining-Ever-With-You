"""Private, single-user pipe to the local Qing synthesizer. No HTTP listener."""
import base64
import json
import os
import queue
import subprocess
import threading
from types import SimpleNamespace

from opencc import OpenCC

from local_services import ServiceError
from qing_worker import ROOT, WEIGHTS, references
from yining_agent import speech

ENGINE = ROOT / "runtime/qing-env/Scripts/python.exe"
WORKER = ROOT / "scripts/qing_worker.py"
QING = "以寧 · 晴（自动）"
STANDARD = "本地默认"
SILENT = "仅字幕"
AZURE = "Azure 语音"


def installed():
    return (ENGINE.is_file() and (WEIGHTS / "model.safetensors").is_file()
            and (WEIGHTS / "speech_tokenizer/model.safetensors").is_file()
            and (WEIGHTS / "ready").is_file())


INSTALL_STATUS = {
    b"QING cpu": "已选择 CPU，正在安装独立的 PyTorch 环境…",
    b"QING cu128": "检测到 NVIDIA 显卡，正在安装 CUDA 版 PyTorch…",
    b"QING packages": "正在安装并检查语音依赖…",
    b"QING weights": "正在下载或核对模型（约 4.54 GB），首次安装较久…",
    b"QING load": "已安装，正在加载模型并生成两段试听…",
}


def install(report=None):
    command = ["powershell.exe", "-NoProfile", "-File", str(ROOT / "scripts/setup-qing.ps1")]
    env = worker_env()
    # The installer downloads public packages. Only the running voice is offline.
    env.pop("HF_HUB_OFFLINE")
    env.pop("TRANSFORMERS_OFFLINE")
    try:
        with subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as result:
            for line in result.stdout:
                # Only display known stages. Never echo installer output or URLs.
                status = INSTALL_STATUS.get(line.strip())
                if report and status:
                    report(status)
    except OSError:
        raise ServiceError("无法启动安装器，请在项目目录运行 .\\scripts\\setup-qing.ps1。") from None
    if result.returncode or not installed():
        raise ServiceError("安装未完成。请在 PowerShell 中重跑 .\\scripts\\setup-qing.ps1 检查网络或磁盘空间。")


def worker_env():
    # Never inherit model credentials, cloud configuration or Python search paths.
    allowed = {"SYSTEMROOT", "WINDIR", "PATH", "PATHEXT", "TEMP", "TMP", "USERPROFILE",
               "LOCALAPPDATA", "APPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "COMSPEC",
               "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "CUDA_PATH", "HOMEDRIVE",
               "HOMEPATH", "SYSTEMDRIVE", "PROGRAMDATA"}
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    gpu = os.environ.get("CUDA_VISIBLE_DEVICES", "0").split(",")[0]
    env.update(CUDA_VISIBLE_DEVICES=gpu, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
               HF_HUB_DISABLE_TELEMETRY="1", HF_HOME=str(ROOT / "runtime/qing-cache"),
               TOKENIZERS_PARALLELISM="false", PYTHONUTF8="1")
    return env


def spawn():
    if not installed():
        raise ServiceError("请先运行 .\\scripts\\setup-qing.ps1 安装「晴」，再重开启动器。")
    try:
        references()
        return subprocess.Popen([str(ENGINE), "-I", "-u", str(WORKER)], cwd=ROOT,
                                env=worker_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, ValueError):
        raise ServiceError("「晴」的运行环境或参考音不完整，请重新安装。") from None


def _receive(pipe, frames):
    try:
        for line in pipe:
            frames.put(json.loads(line))
    except (ValueError, OSError):
        pass
    finally:
        frames.put(None)


class LineError(RuntimeError):
    """The synthesizer rejected one line but is ready for another."""


class QingVoice:
    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self.device = ""
        self._diction = {False: OpenCC("s2tw"), True: OpenCC("t2s")}

    @property
    def label(self):
        return "晴 · 单卡流式" if self.device == "cuda" else "晴 · CPU 整句合成（较慢）"

    def _read(self, timeout):
        try:
            frame = self._frames.get(timeout=timeout)
        except queue.Empty:
            raise RuntimeError("voice timeout") from None
        if not isinstance(frame, dict):
            raise RuntimeError("voice unavailable")
        if "error" in frame:
            raise LineError("voice rejected line")
        return frame

    def start(self):
        with self._lock:
            if self._proc and self._proc.poll() is None:
                return
            self._proc = spawn()
            self._frames = queue.Queue()
            self._pending = False
            threading.Thread(target=_receive, args=(self._proc.stdout, self._frames), daemon=True).start()
            try:
                self.device = self._read(180).get("ready")
                if self.device not in ("cuda", "cpu"):
                    raise RuntimeError("voice not ready")
            except RuntimeError:
                self.stop()
                raise ServiceError("「晴」加载失败。请检查可用内存，重跑 setup-qing.ps1，未切换音色。") from None

    def attach(self, provider):
        if os.getenv("YINING_VOICE_ENGINE") == "windows":
            raise ServiceError("请取消 YINING_VOICE_ENGINE=windows，才能启用「晴」。")
        self.start()
        provider.speech_streamer = self.stream
        provider.require_directed_voice = True

    def stream(self, text, instruction, *, tone="gentle"):
        cold = tone == "still"
        payload = dict(text=self._diction[cold].convert(text), tone=tone, instruction=instruction)
        with self._lock:
            proc = self._proc
            if not proc or proc.poll() is not None:
                raise RuntimeError("voice stopped")
            try:
                # If Unity interrupted the last stream, discard its tail before
                # accepting another line. Keep the warmed model resident.
                while self._pending:
                    try:
                        self._pending = not self._read(30).get("done")
                    except LineError:
                        self._pending = False
                proc.stdin.write((json.dumps(payload) + "\n").encode("ascii"))
                proc.stdin.flush()
                self._pending = True
                while True:
                    frame = self._read(165 if self.device == "cpu" else 30)
                    if frame.get("done"):
                        self._pending = False
                        return
                    yield base64.b64decode(frame.get("audio", ""), validate=True)
            except LineError:
                self._pending = False
                raise
            except (OSError, ValueError, RuntimeError):
                self.stop()
                raise RuntimeError("voice unavailable") from None

    def audition(self):
        import winsound
        self.start()
        for tone, text in (("gentle", "你來啦，先坐一下。"), ("still", "你剛剛說，還有誰？")):
            body = SimpleNamespace(tone=tone, text=text)
            pcm = b"".join(speech.directed_chunks(self.stream, body))
            winsound.PlaySound(speech.wav(pcm), winsound.SND_MEMORY)

    def stop(self):
        proc, self._proc = self._proc, None
        self.device = ""
        if not proc:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        proc.stdin.close()
        proc.stdout.close()
