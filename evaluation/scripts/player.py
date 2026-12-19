"""Exercise real Windows players against fresh loopback services, no player data."""

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "runtime"
PLAYER = RUN / "Windows/Yining.exe"
URL = "http://127.0.0.1:18765"
START = subprocess.STARTUPINFO()
START.dwFlags |= subprocess.STARTF_USESHOWWINDOW
START.wShowWindow = 0


def play(phase, options=()):
    log = RUN / f"player-{phase}.log"
    args = [str(PLAYER), "-force-d3d11", "-job-worker-count", "2", "-screen-width", "1280",
            "-screen-height", "720", "-screen-fullscreen", "0", "-logFile", str(log),
            "--yining-probe", phase, *options]
    result = subprocess.run(args, cwd=PLAYER.parent, timeout=170, startupinfo=START)
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    checks = [line for line in lines if "YINING_" in line or "Exception:" in line]
    print("\n".join(checks), flush=True)
    if result.returncode or not any("code=0 passed" in line for line in checks):
        raise RuntimeError(f"Probe {phase} failed. Inspect {log.name}")
    return checks


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--skip-actor", action="store_true")
    parser.add_argument("--actor-only", action="store_true")
    parser.add_argument("--local-voice", action="store_true")
    parser.add_argument("--check-fallback", action="store_true")
    parser.add_argument("--dates-only", action="store_true")
    options = parser.parse_args()
    if not options.skip_actor and not options.dates_only:
        play("actor")
    if options.actor_only:
        return
    db = RUN / ("player-" + uuid.uuid4().hex + ".db")
    env = dict(os.environ, PYTHONPATH=str(ROOT / "agent/src"), YINING_DB=str(db),
               YINING_PROVIDER="mock", YINING_SOURCE="unity", PYTHONUTF8="1",
               YINING_LOCAL_VOICE="1" if options.local_voice else "0")
    results = {}
    phases = ["dates"] if options.dates_only else ["record", "recall", "correct", "clear"]
    if options.check_fallback:
        phases.append("silent")
    for phase in phases:
        if phase == "silent":
            env["YINING_LOCAL_VOICE"] = "0"
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", 18765)) == 0:
                raise RuntimeError("Test port is occupied")
        process = subprocess.Popen([sys.executable, __file__, "--child"],
                                   cwd=ROOT, env=env, startupinfo=START, stdin=subprocess.PIPE)
        try:
            with httpx.Client(base_url=URL, timeout=3, trust_env=False) as client:
                for _ in range(100):
                    if process.poll() is not None:
                        raise RuntimeError("Agent startup failed")
                    try:
                        if client.get("/health").json()["provider"].startswith("mock:"):
                            break
                    except httpx.HTTPError:
                        time.sleep(.15)
                else:
                    raise RuntimeError("Agent startup timeout")
                if phase == "clear":
                    client.post("/v1/memories/clear", json={"profile_id": "unity_probe",
                                                           "confirm": True}).raise_for_status()
                flags = ["--xr-sim"] if phase == "correct" else []
                if options.local_voice or phase == "silent":
                    flags.append("--local-voice")
                initial = client.get("/v1/memories?profile_id=unity_probe").json()["items"]
                checks = play(phase, flags)
                final = client.get("/v1/memories?profile_id=unity_probe").json()["items"]
                state = client.get("/v1/state?profile_id=unity_probe").json()
                if phase in ("record", "recall"):
                    assert state["relationship"]["trust"] > .75
                if phase == "clear":
                    assert not final
                results[phase] = dict(initial=initial, final=final, checks=checks,
                                      relationship=state["relationship"])
        finally:
            process.stdin.close()
            if process.wait(timeout=15) != 0:
                raise RuntimeError("Test server shutdown failed")
    (RUN / "player-results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2),
                                            encoding="utf-8")


def serve():
    import uvicorn
    from yining_agent.api import create_app
    from yining_agent.providers import MockProvider

    worker = uvicorn.Server(uvicorn.Config(create_app(provider=MockProvider()), access_log=False, proxy_headers=False))

    def watch_parent():
        sys.stdin.buffer.read(1)
        worker.should_exit = True

    with socket.socket() as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 18765))
        threading.Thread(target=watch_parent, daemon=True).start()
        worker.run(sockets=[listener])


if __name__ == "__main__":
    serve() if "--child" in sys.argv else run()
