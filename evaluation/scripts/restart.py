"""Run real loopback HTTP against fresh Uvicorn processes and a temporary SQLite file."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).resolve()
FIXTURE = ROOT / "protocols/turn.json"
RESULTS = ROOT / "evaluation/results"
SOURCE = ROOT / "agent/src"
sys.path.insert(0, str(SOURCE))
CASES = {
    "PERSIST-01": "舊會話告知烏龍茶。重啟後推薦烏龍茶並指向 tea_oolong。",
    "PERSIST-02": "共同查看第一本書並回執。重啟後正確引用 book_01。",
    "PERSIST-03": "約好一起看書並共同看第二本，重啟後約定、事件、信任均保留。",
    "CORRECT-01": "保存烏龍茶後重啟，編輯為紅茶，再重啟應僅推薦 tea_black。",
    "DELETE-01": "刪單筆及清空後各重啟一次，均不得回憶曾經看過的書。",
    "UNKNOWN-01": "提問從未有過的共同旅行，承認不確定，不產生記憶。",
    "PSYCH-01": "一般交友無負面推定，故意違約生氣，澄清後重啟信任復原。",
    "FAIL-01": "協程逾時已取消，提示等太久，拒絕重疊請求，下一輪可正常回答。",
    "FAIL-02": "拒絕虛構 ID 和已消失的目標，提示看不到或碰不到，無錯誤記憶，後續動作可成功。",
}
DELAY = "請稍後回覆這句"
MISSING = "請確認測試項目"
HISTORY = "還記得上次我們一起看了哪本書嗎？"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def require(value, message):
    if not value:
        raise AssertionError(message)


async def worker(generation: int):
    """Own the port and DB inside a throwaway working directory, no service credentials."""
    import uvicorn
    from yining_agent.api import create_app
    from yining_agent.contracts import RULES, Intent, Proposal
    from yining_agent.providers import MockProvider

    class ControlledProvider(MockProvider):
        name = "mock:restart-fixtures-v1"

        async def propose(self, request, memories, state, expression):
            if request.input.text == DELAY:
                Path("running").write_text(now(), encoding="ascii")
                try:
                    await asyncio.sleep(RULES.provider_timeout_seconds + 12)
                except asyncio.CancelledError:
                    Path("cancelled").write_text(now(), encoding="ascii")
                    raise
            if request.input.text == MISSING:
                return Proposal(
                    speech_before="我看看。", memory_refs=[],
                    actions=[Intent(type="inspect", target_id="missing_target")],
                )
            return await super().propose(request, memories, state, expression)

    run_id = os.environ.pop("RESTART_WORKER_ID")
    app = create_app(Path("fixture.sqlite"), source="mock_world", provider=ControlledProvider())
    config = uvicorn.Config(app, host="127.0.0.1", port=0, access_log=False, log_level="error")
    server = uvicorn.Server(config)
    while True:
        bound = socket.socket()
        bound.bind(("127.0.0.1", 0))
        port = bound.getsockname()[1]
        if port not in {8765, 18765}:
            break
        bound.close()
    with bound:
        task = asyncio.create_task(server.serve(sockets=[bound]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("server_did_not_start")
                await asyncio.sleep(0.02)
            ready = dict(port=port, pid=os.getpid(), run_id=run_id, ready_at=now(), generation=generation,
                         provider_timeout_s=RULES.provider_timeout_seconds)
            # Sandbox-backed Windows temporary directories can reject rename operations.
            Path(f"ready-{generation}.json").write_text(json.dumps(ready), encoding="ascii")
            Path(f"ready-{generation}.flag").touch()
            # The watchdog also stops the child if the test driver exits abnormally.
            deadline = time.monotonic() + 180
            while not Path(f"stop-{generation}").exists() and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
        finally:
            server.should_exit = True
            await task


class Replay:
    def __init__(self, temp: Path):
        self.temp = temp
        self.processes = []
        self.rows = []
        self.client = None
        self.number = 0
        self.generation = 0

    @contextmanager
    def server(self):
        """Start, health-check and fully reap one worker before opening the next."""
        self.generation += 1
        n = self.generation
        launched = now()
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("YINING_")}
        run_id = secrets.token_hex(24)
        env.update(PYTHONUTF8="1", YINING_PROVIDER="mock", RESTART_WORKER_ID=run_id)
        proc = subprocess.Popen(
            [sys.executable, str(SCRIPT), "--worker", str(n)], cwd=self.temp, env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            flag = self.temp / f"ready-{n}.flag"
            deadline = time.monotonic() + 90
            while not flag.exists():
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("worker startup failed")
                time.sleep(0.05)
            ready = json.loads(flag.with_suffix(".json").read_text(encoding="ascii"))
            # A Windows venv redirector can own Popen.pid and forward to another
            # interpreter. Verify this launch using a fresh value shared only
            # with that child; keep the value out of all published artifacts.
            require(ready.pop("run_id") == run_id and ready["generation"] == n
                    and proc.poll() is None, "wrong server")
            require(ready["port"] not in (8765, 18765), "forbidden port")
            with httpx.Client(base_url=f'http://127.0.0.1:{ready["port"]}',
                              timeout=40, trust_env=False) as client:
                self.client = client
                health = client.get("/health").raise_for_status().json()
                require(health["source"] == "mock_world" and health["provider"].startswith("mock:"),
                        "wrong source")
                self.processes.append(dict(launched=launched, launcher_pid=proc.pid, health=health, **ready))
                yield
        finally:
            (self.temp / f"stop-{n}").touch()
            try:
                _, error = proc.communicate(timeout=40)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=20)
                raise
            if proc.returncode:
                raise RuntimeError(error.decode("utf-8", errors="replace")[-1600:])
        db = self.temp / "fixture.sqlite"
        self.processes[-1].update(exited_at=now(), exit_code=proc.returncode,
                                  sqlite_sha256=hashlib.sha256(db.read_bytes()).hexdigest())
        print(f"Generation {n}: exit {proc.returncode}, {len(self.rows)} calls so far", flush=True)

    def call(self, case, method, endpoint, payload=None, status=200):
        started = time.perf_counter()
        record = dict(generation=self.generation, case=case, at=now(), method=method,
                      endpoint=endpoint, request=payload)
        self.rows.append(record)
        result = self.client.request(method, endpoint, json=payload)
        record.update(http_status=result.status_code, latency_ms=round(
            (time.perf_counter() - started) * 1000, 3), response=result.json())
        require(result.status_code == status, f"{case} {endpoint}: {result.status_code} {result.text}")
        return record["response"]

    def get(self, case, what="memories"):
        return self.call(case, "GET", f"/v1/{what}?profile_id={case}")

    def items(self, case):
        return self.get(case)["items"]

    def turn(self, case, text, *, remove=None, status=200):
        self.number += 1
        req = json.loads(FIXTURE.read_bytes())
        req.update(profile_id=case, session_id=f"session_{self.generation}",
                   turn_id=f"turn_{self.number}", request_id=f"req_{self.number}")
        req["input"]["text"] = text
        world = req["world"]
        if remove:
            world["objects"] = [o for o in world["objects"] if o["id"] != remove]
        plan = self.call(case, "POST", "/v1/turns", req, status)
        if status == 200:
            self.get(case, "trace/" + req["turn_id"])
        return plan

    def act(self, case, text, target, verb="inspect", expected_ref=None):
        plan = self.turn(case, text)
        require(len(plan["actions"]) == 1, f"{case}: missing or extra action")
        action = plan["actions"][0]
        require(action["target_id"] == target and action["type"] == verb, f"{case}: wrong action")
        if expected_ref:
            require(plan["memory_refs"] == [expected_ref], f"{case}: wrong reference")
        require("我看到" not in plan["speech_before"], "premature success")
        result = dict(
            protocol_version="1.0", profile_id=case, session_id=f"session_{self.generation}",
            turn_id=plan["turn_id"], plan_id=plan["plan_id"], action_id=action["action_id"],
            status="succeeded", duration_ms=0, world_revision=plan["world_revision"],
            observed_events=[dict(event_id="event_" + plan["turn_id"], actor="yining",
                                  target_id=target, action=verb, participants=["player", "yining"])],
        )
        receipt = self.call(case, "POST", "/v1/actions/results", result)
        require(receipt["status"] == "succeeded" and receipt["speech_after"], "missing feedback")
        return plan

    def unknown(self, case, text):
        plan = self.turn(case, text)
        require("不太確定" in plan["speech_before"] and not plan["memory_refs"]
                and not plan["actions"] and not self.items(case), f"{case}: invented event")

    def check_timeout(self):
        case = "FAIL-01"
        start = time.perf_counter()
        with ThreadPoolExecutor(max_workers=1) as pool:
            waiting = pool.submit(self.turn, case, DELAY)
            while not (self.temp / "running").exists():
                require(not waiting.done() and time.perf_counter() - start < 25, "provider not entered")
                time.sleep(0.01)
            overlap = self.turn(case, "你好", status=409)
            require(overlap["detail"] == "turn_in_progress", "overlapping reply")
            reply = waiting.result(timeout=35)
        elapsed = time.perf_counter() - start
        expected = self.processes[-1]["provider_timeout_s"]
        require(elapsed >= expected - 0.05 and (self.temp / "cancelled").exists(), "not cancelled")
        require(reply["provider"] == "fallback:TimeoutError" and not reply["actions"], "no timeout")
        message = reply["speech_before"]
        require("等太久" in message and "再試" in message and "沒聽清楚" not in message
                and "看不到" not in message, "misleading timeout explanation")
        require("歡迎" in self.turn(case, "你好")["speech_before"] and not self.items(case),
                "did not recover")
        return dict(elapsed_seconds=round(elapsed, 3), threshold_seconds=expected,
                    entered=(self.temp / "running").read_text(encoding="ascii"),
                    cancelled=(self.temp / "cancelled").read_text(encoding="ascii"))

    def run(self):
        p1, p2, p3 = "PERSIST-01", "PERSIST-02", "PERSIST-03"
        correct, delete, psych = "CORRECT-01", "DELETE-01", "PSYCH-01"
        with self.server():
            for case in CASES:
                require(self.items(case) == [], f"{case}: initial save not empty")
            for case in (p1, correct):
                self.turn(case, "我喜歡喝烏龍茶")
            pref = self.items(p1)[0]
            self.act(p2, "一起看第一本書", "book_01")
            self.turn(p3, "我們約好在遊戲裡一起看書")
            self.act(p3, "一起看第二本書", "book_02")
            trust = self.get(p3, "state")["relationship"]["trust"]
            require(trust > 0.75, "promise not fulfilled")
            self.act(delete, "一起看第二本書", "book_02")
            self.turn(psych, "我今天跟朋友吃飯")
            require(self.get(psych, "state")["relationship"]["trust"] == 0.75, "social penalty")
            angry = self.turn(psych, "我故意違反了我們的約定")
            require(angry["expression"]["preset"] == "angry", "no angry response")
            require(self.get(psych, "state")["relationship"]["trust"] < 0.75, "no trust update")

        with self.server():
            plan = self.act(p1, "推薦我喝什麼？", "tea_oolong", "point_at", pref["id"])
            require("烏龍茶" in plan["speech_before"], "wrong drink")
            for case, label in [(p2, "第一本書"), (p3, "第二本書")]:
                episode = next(m for m in self.items(case) if m["kind"] == "episode")
                require(episode["source_kind"] == "mock_world" and episode["session_id"] == "session_1"
                        and episode["created_at"] and episode["observation"]["participants"]
                        == ["player", "yining"], "missing provenance")
                response = self.turn(case, HISTORY)
                require(response["memory_refs"] == [episode["id"]]
                        and label in response["speech_before"], "wrong episode")
            require(self.get(p3, "state")["relationship"]["trust"] == trust, "lost trust")
            require("看書" in self.turn(p3, "還記得我們的約定嗎？")["speech_before"], "lost promise")
            old = self.items(correct)[0]["id"]
            changed = self.call(correct, "PATCH", f"/v1/memories/{old}?profile_id={correct}",
                                {"value": "紅茶"})
            require(changed["supersedes_id"] == old, "lost correction chain")
            item = self.items(delete)[0]
            self.call(delete, "DELETE", f'/v1/memories/{item["id"]}?profile_id={delete}')
            self.call(delete, "GET", f'/v1/trace/{item["turn_id"]}?profile_id={delete}', status=404)
            require(self.get(psych, "state")["relationship"]["trust"] < 0.75, "lost prior conflict")
            repair = self.turn(psych, "是誤會，我沒有違約")
            require(repair["expression"]["preset"] == "relaxed", "no clarification")
            self.unknown("UNKNOWN-01", "我們上次去巴黎旅行了嗎？")

        with self.server():
            plan = self.act(correct, "推薦我喝什麼？", "tea_black", "point_at", changed["id"])
            require("紅茶" in plan["speech_before"] and "烏龍茶" not in plan["speech_before"],
                    "old drink still selected")
            self.unknown(delete, HISTORY)
            self.act(delete, "一起看第一本書", "book_01")
            self.call(delete, "POST", "/v1/memories/clear", {"profile_id": delete, "confirm": True})
            restored = self.get(psych, "state")
            require(restored["relationship"]["trust"] == 0.75 and restored["affect"]["anger"] == 0,
                    "stale contribution after clarification")

        with self.server():
            self.unknown(delete, HISTORY)
            require(not self.get(delete, "state")["source_event_ids"], "stale derived state")
            timeout = self.check_timeout()
            case = "FAIL-02"
            bad = self.turn(case, MISSING)
            require(not bad["actions"] and bad["provider"] == "fallback:ValueError", "unknown target")
            absent = self.turn(case, "一起看第二本書", remove="book_02")
            require(not absent["actions"] and absent["provider"] == "fallback:ValueError"
                    and not self.items(case), "missing object treated as success")
            for rejected in (bad, absent):
                message = rejected["speech_before"]
                require("看不到或碰不到" in message and "沒聽清楚" not in message
                        and "等太久" not in message, "misleading target explanation")
            self.act(case, "一起看第一本書", "book_01")
            require([m["value"] for m in self.items(case)] == ["book_01"], "target recovery failed")
        return timeout


def main():
    with tempfile.TemporaryDirectory(prefix="yining-restart-") as temp:
        replay = Replay(Path(temp))
        timeout = replay.run()
        report = dict(
            scope="loopback HTTP / Uvicorn / SQLite / mock:restart-fixtures-v1 / mock_world",
            python=sys.version.split()[0], fixture_sha256=hashlib.sha256(FIXTURE.read_bytes()).hexdigest(),
            processes=replay.processes, timeout=timeout, http_calls=len(replay.rows),
            results={k: dict(expected=v, passed=True,
                             calls=[i for i, r in enumerate(replay.rows, 1) if r["case"] == k])
                     for k, v in CASES.items()},
        )
        RESULTS.mkdir(exist_ok=True, parents=True)
        with gzip.open(RESULTS / "restart.traces.jsonl.gz", "wt", encoding="utf-8", newline="\n") as out:
            for row in replay.rows:
                out.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        (RESULTS / "restart.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print("Passed:", ", ".join(CASES), timeout)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        asyncio.run(worker(int(sys.argv[2])))
    else:
        main()
