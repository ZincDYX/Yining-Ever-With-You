"""Opt-in Windows smoke test with synthesized speech and a real loopback model."""
import io
import sys
import time
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "agent/src")]
import local_services
from yining_agent.api import create_app
from yining_agent.contracts import TurnRequest
from yining_agent.providers import ChatProvider


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def synth(client, text):
    response = client.post("/v1/speech", json={"text": text, "locale": "zh-CN"})
    response.raise_for_status()
    audio = response.content
    with wave.open(io.BytesIO(audio)) as wav:
        require(wav.getnframes() > 1000, "Expected nonempty Windows speech")
    return audio


def recognize(client, text):
    wav = synth(client, text)
    with httpx.Client(timeout=30, trust_env=False) as asr:
        res = asr.post("http://127.0.0.1:8766/transcribe", content=wav,
                       headers={"Content-Type": "audio/wav", "X-Yining-ASR": "1"})
        res.raise_for_status()
        return res.json()["text"]


def run(provider, services, path):
    services.speech()
    with TestClient(create_app(":memory:", provider=provider, local_voice=True)) as client:
        words = [recognize(client, line) for line in
                 ("我平时最喜欢喝乌龙茶。", "你还记得我喜欢喝什么茶吗？")]
    services.stop(8766)
    print("Whisper", words, flush=True)
    require("烏龍" in words[0] or "乌龙" in words[0], "ASR lost the preference")
    require("茶" in words[1], "ASR lost the question")
    services.model(provider)
    stored = None
    for day, transcript in enumerate(words, 1):
        # Create a fresh application, session and connection to the same temporary SQLite file.
        with TestClient(create_app(path, source="mock_world", provider=provider, local_voice=True)) as client:
            req = TurnRequest.model_validate_json((ROOT / "protocols/turn.json").read_bytes())
            req.session_id, req.request_id, req.turn_id = (uuid4().hex for _ in range(3))
            req.date_number = day
            req.input.source, req.input.text = "asr", transcript
            session = dict(profile_id=req.profile_id, session_id=req.session_id)
            command = "start" if day == 1 else "next"
            client.post("/v1/dates", json=dict(session, command=command, day=day-1)).raise_for_status()
            start = time.perf_counter()
            response = client.post("/v1/turns", json=req.model_dump(mode="json"))
            response.raise_for_status()
            plan = response.json()
            print(day, plan["provider"], plan["speech_before"], round(time.perf_counter()-start, 2), flush=True)
            require(plan["provider"] == provider.name and not plan["actions"], "Failed or unrequested action")
            synth(client, plan["speech_before"])
            if day == 1:
                data = client.get("/v1/memories", params=dict(profile_id=req.profile_id)).json()
                matches = [r["id"] for r in data["items"] if r["value"] == "烏龍茶"]
                require(len(matches) == 1, "Preference was not saved exactly once")
                stored = matches[0]
                client.post("/v1/dates", json=dict(session, command="end", day=1)).raise_for_status()
            else:
                require(stored in plan["memory_refs"], "Reply did not cite the original memory")
                line = plan["speech_before"]
                require(any(x in line for x in ("烏龍", "乌龙")), "Incorrect answer")
                require("你" in line and not any(x in line for x in ("紅茶", "红茶")), "Check attribution")
    print("PASS Windows TTS / Whisper / model / SQLite restart / cited recall / Windows TTS")


if __name__ == "__main__":
    config = local_services.defaults()
    if not config:
        raise SystemExit("Configure a local model first.")
    model = ChatProvider(**config)
    require(model.loopback and not model.key, "This smoke test requires a keyless loopback model")
    services = local_services.Services()
    try:
        with TemporaryDirectory() as folder:
            run(model, services, Path(folder) / "test.db")
    finally:
        services.stop()
