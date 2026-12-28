"""Native model launcher support. No key on disk unless the user opts into Windows DPAPI."""
import asyncio
import ctypes
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from threading import Thread
from uuid import uuid4

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent/src"))
from yining_agent.api import create_app
from yining_agent.contracts import Senses, TurnRequest
from yining_agent.coordinator import Coordinator
from yining_agent.memory import MemoryStore
from yining_agent.providers import ChatProvider
from yining_agent.story import ACTIVE, StoryBook, compile_book

PROFILE = ROOT / "runtime/model.windows.dpapi"
PLAYER = ROOT / "runtime/Windows/Yining.exe"


class Blob(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def protected(data, decrypt=False):
    if os.name != "nt":
        raise OSError("Windows only")
    crypto = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buffer))
    result = Blob()
    transform = crypto.CryptUnprotectData if decrypt else crypto.CryptProtectData
    try:
        if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(result.data, result.length)
    finally:
        ctypes.memset(source.data, 0, source.length)
        if result.data:
            ctypes.memset(result.data, 0, result.length)
            kernel.LocalFree(ctypes.c_void_p(result.data))


def save(config):
    raw = protected(json.dumps(config, ensure_ascii=False).encode("utf8"))
    PROFILE.parent.mkdir(exist_ok=True)
    temp = PROFILE.with_suffix(".tmp")
    temp.write_bytes(raw)
    os.replace(temp, PROFILE)


def load():
    if PROFILE.stat().st_size > 65536:
        raise ValueError("invalid profile")
    return json.loads(protected(PROFILE.read_bytes(), decrypt=True))


def message(code):
    if code.startswith("review_"):
        return "模型已响应，台词未通过证据检查。请重测或更换模型。"
    return {
        "http_401": "鉴权失败，请检查密钥。",
        "http_403": "当前账户无权使用此模型。",
        "http_404": "找不到接口或模型，请核对 Base URL 和模型 ID。",
        "http_429": "服务限流或额度不足，请检查服务商控制台。",
        "http_400": "请求格式不兼容。可改输出格式或勾选旧版 max_tokens 后重测。",
        "http_422": "服务拒绝参数，请检查模型和 JSON 模式。",
        "ConnectError": "连接失败，请检查服务地址、网络和证书。",
        "timeout": "对话超时，请检查网络或模型响应速度。",
        "invalid_reading": "输入解读格式异常，请核对流式输出设置。",
        "invalid_judgment": "核验格式异常，请核对模型兼容性。",
        "echoed_input": "模型只复述了问题，请更换模型后再测。",
        "unused_preference": "回答引用了偏好记录，但没有说出对应的内容。",
        "ValidationError": "模型输出不符合协议。可尝试严格 JSON Schema 或更换模型。",
        "incomplete_response": "模型拒答或输出被截断，请检查模型的推理和输出限制。",
    }.get(code, "未通过检查，请核对模型与输出模式。")


async def probe(provider, *, on_trace=None):
    """Live requests with a synthetic player, default character and in-memory DB."""
    empty = StoryBook(format="yining.canon.v1", revision=0, finals={})
    token = ACTIVE.set((empty, *compile_book(empty)))
    store = MemoryStore(":memory:")
    try:
        core = Coordinator(store, provider, "FullSystem", "mock_world")
        req = TurnRequest.model_validate_json((ROOT / "protocols/turn.json").read_bytes())
        req.request_id, req.turn_id = uuid4().hex, uuid4().hex
        req.input.text = "照我平时的口味，你会建议我喝哪一杯？先说说看，不用动手。"
        if getattr(provider, "output", "") == "live":
            req.world.senses = Senses(room=True, posture="bed", seat="standing", distance=1.9)
            req.input.text = "还记得我最喜欢喝什么吗？"
        with store.transaction() as db:
            store.learn(db, req.profile_id, "previous", "taste", "我喜歡烏龍茶")
        async with provider.connections():
            plan = await core.turn(req)
        with store.transaction() as db:
            trace = json.loads(db.execute("SELECT trace FROM turns WHERE turn=?", (req.turn_id,)).fetchone()[0])
        if on_trace is not None:
            on_trace(trace)
        if trace["error"]:
            return False, message(trace["error"])
        recalled = plan.memory_refs and ("烏龍" in plan.speech_before or "乌龙" in plan.speech_before)
        status = "正确引用了上次的乌龙茶偏好" if recalled else "未核实乌龙茶记忆引用"
        if plan.actions:
            status = "模型触发了未请求的动作，请重新检查。"
        label = "流式对话已响应" if getattr(provider, "output", "") == "live" else "对话已响应"
        return bool(recalled and not plan.actions), f"{label} · {trace['elapsed_ms']/1000:.1f} 秒 · {status}"
    finally:
        store.close()
        ACTIVE.reset(token)


class Session:
    def __init__(self, provider, path, port=8765, local_voice=None):
        app = create_app(path=path, provider=provider, local_voice=local_voice)
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
            access_log=False, proxy_headers=False, log_config=None, log_level="error", ws="none",
            timeout_graceful_shutdown=2))
        self.thread = Thread(target=self.server.run, daemon=True)

    def start(self):
        self.thread.start()
        deadline = time.monotonic() + 6
        while self.thread.is_alive() and time.monotonic() < deadline:
            if self.server.started:
                return
            time.sleep(.05)
        self.stop()
        raise OSError("Agent unavailable")

    def stop(self):
        self.server.should_exit = True
        self.thread.join(timeout=4)


def play(flags=()):
    clean = {k: v for k, v in os.environ.items()
             if not k.upper().startswith(("YINING_", "OPENAI_", "AZURE_", "DEEPSEEK_", "HF_TOKEN"))}
    return subprocess.Popen([str(PLAYER), "-force-d3d11", "-screen-fullscreen", "0",
                      "-screen-width", "1280", "-screen-height", "720", *flags], cwd=ROOT, env=clean)


if __name__ == "__main__":
    from yining_agent.providers import configured_provider
    provider = configured_provider()
    if not isinstance(provider, ChatProvider):
        raise SystemExit("Configure YINING_PROVIDER=chat first.")
    ok, detail = asyncio.run(probe(provider))
    print(detail)
    sys.exit(0 if ok else 1)
