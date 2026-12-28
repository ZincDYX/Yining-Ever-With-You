"""Optional services owned by the native launcher. Reuse only verified loopback listeners."""
import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / "runtime/local-ollama.json"
URL = "http://127.0.0.1:11439/v1"
ASR = ROOT / ".venv-asr/Scripts/python.exe"


class ServiceError(RuntimeError):
    pass


def defaults():
    if os.getenv("YINING_MODEL"):
        return dict(model=os.environ["YINING_MODEL"], key=os.getenv("YINING_API_KEY", ""),
                    url=os.getenv("YINING_BASE_URL") or os.getenv("YINING_CHAT_URL", ""),
                    legacy_limit=os.getenv("YINING_LEGACY_LIMIT") == "1",
                    output=os.getenv("YINING_OUTPUT", "live"))
    if LOCAL.is_file():
        return dict(model=json.loads(LOCAL.read_bytes())["model"], key="", url=URL,
                    legacy_limit=True, output="json_schema")


class Services:
    def __init__(self):
        self.children = {}

    def ensure(self, port, uri, check, command, extra, message):
        with httpx.Client(trust_env=False, timeout=2) as client:
            def ready():
                try:
                    result = client.get(f"http://127.0.0.1:{port}/{uri}")
                    return result.status_code == 200 and check(result.json())
                except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
                    return False

            if ready():
                return
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    raise ServiceError(f"端口 {port} 已占用，服务或模型不匹配。")
            if not command[0] or not Path(command[0]).is_file():
                raise ServiceError(message)
            env = {k: v for k, v in os.environ.items()
                   if not k.upper().startswith(("YINING_", "OPENAI_", "AZURE_", "DEEPSEEK_", "HF_TOKEN"))}
            proc = subprocess.Popen(command, cwd=ROOT, env={**env, **extra},
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            self.children[port] = proc
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline and proc.poll() is None:
                if ready():
                    return
                time.sleep(.2)
            self.stop(port)
            raise ServiceError(message)

    def model(self, provider):
        if not LOCAL.is_file() or provider.url != URL + "/chat/completions":
            return
        models = Path(json.loads(LOCAL.read_bytes())["models"])
        if not models.is_absolute() or not models.is_dir():
            raise ServiceError("本地模型目录不可用，请检查 runtime/local-ollama.json。")
        self.ensure(11439, "api/tags", lambda data: any(m["name"] == provider.model for m in data["models"]),
                    [shutil.which("ollama.exe", path=os.environ.get("PATH", "")), "serve"],
                    dict(OLLAMA_MODELS=str(models), OLLAMA_HOST="127.0.0.1:11439",
                         OLLAMA_NO_CLOUD="1", OLLAMA_CONTEXT_LENGTH="4096",
                         OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS="1",
                         OLLAMA_KEEP_ALIVE="2m"),
                    "本机 Ollama 或指定模型不可用。请核对模型 ID 和安装目录。")
        provider.local_revision = not provider.key and provider.output == "json_schema"

    def speech(self):
        from mandarin_stream import installed
        streaming = installed()
        def ready(data):
            return (data["service"] == "yining-asr" and data["version"] == 1 and
                    (not streaming or data.get("model") == "zipformer-zh"))

        self.ensure(8766, "health", ready,
                    [ASR, ROOT / "scripts/yining_asr.py"], {},
                    "语音识别未就绪。请先运行 scripts/setup-voice.ps1，或取消麦克风选项用 T 输入。")

    def stop(self, port=None):
        for key in list(self.children):
            if port is None or port == key:
                proc = self.children.pop(key)
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
