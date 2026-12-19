"""Offline course ablations. Only use synthetic, versioned data and a new temporary DB."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import platform
import re
import sys
import tempfile
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "evaluation/datasets/benchmark.json"
FIXTURE = ROOT / "protocols/turn.json"
RESULTS = ROOT / "evaluation/results"
MODES = ("NoMemory", "NaiveMemory", "StructuredMemory", "FullSystem")
MOCK_ID = "mock:rules-v1"
sys.path.insert(0, str(ROOT / "agent/src"))


def serialized(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def manifest() -> dict:
    """Hash data, rules, profile and mock implementation without including local paths."""
    files = [DATA, FIXTURE, Path(__file__).resolve()]
    files += sorted((ROOT / "config").glob("*.json"))
    files += sorted((ROOT / "agent/src/yining_agent").rglob("*.py"))
    return {
        "provider": MOCK_ID, "world": "mock_world", "interaction": "FastAPI TestClient",
        "parameters": {"temperature": None, "seed": None, "network": False},
        "python": platform.python_version(), "os": platform.system(), "arch": platform.machine(),
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "sha256": {
            p.relative_to(ROOT).as_posix(): hashlib.sha256(
                p.read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest() for p in files
        },
    }


def request(client, method, url, **kwargs):
    response = client.request(method, url, **kwargs)
    if not response.is_success:
        raise RuntimeError(f"{url}: HTTP {response.status_code} {response.text[:300]}")
    return response.json()


def prepare_world(fixture: dict) -> dict:
    world = json.loads(FIXTURE.read_bytes())["world"]
    world["objects"] = [o for o in world["objects"] if o["id"] != fixture.get("remove")]
    for obj in world["objects"]:
        if obj["id"] == fixture.get("blocked"):
            obj["reachable"] = False
    if "unsupported" in fixture:
        world["capabilities"].remove(fixture["unsupported"])
    if "point" in fixture:
        world["pointed_object_id"] = fixture["point"]
        world["pointed_at"] = datetime.now(timezone.utc).isoformat()
    return world


class Session:
    """Replay a scripted scenario using only the same HTTP contracts as the client."""

    def __init__(self, client, profile, fixture):
        self.client = client
        self.profile = profile
        self.fixture = fixture
        self.world = prepare_world(fixture)
        self.turns = []

    def get(self, endpoint: str, **params):
        return request(self.client, "GET", f"/v1/{endpoint}",
                       params={"profile_id": self.profile, **params})

    def run(self, text, phase):
        session = "first" if phase == "given" else "second"
        req = dict(
            protocol_version="1.0", profile_id=self.profile, session_id=session,
            turn_id=f"turn_{len(self.turns)}", request_id=f"req_{len(self.turns)}",
            input={"source": "text", "text": text}, world=deepcopy(self.world),
        )
        started = perf_counter()
        plan = request(self.client, "POST", "/v1/turns", json=req)
        elapsed_ms = round((perf_counter() - started) * 1000, 3)
        if plan["provider"] != MOCK_ID and not plan["provider"].startswith("fallback:"):
            raise RuntimeError("unexpected provider")
        trace = self.get(f'trace/{req["turn_id"]}')
        turn = dict(phase=phase, request=req, plan=plan, latency_ms=elapsed_ms,
                    trace=trace, feedback=[])
        self.turns.append(turn)
        for step, action in enumerate(plan["actions"], 1):
            failure = self.fixture.get("fail") == step and phase == "probe"
            result = self.simulate(req, plan, action, step, failure)
            receipt = request(self.client, "POST", "/v1/actions/results", json=result)
            turn["feedback"].append({"result": result, "receipt": receipt})
            if failure:
                break
        return turn

    def simulate(self, req, plan, action, step, failure):
        """Generate fixture receipts; this does not measure Unity execution success."""
        target, verb = action["target_id"], action["type"]
        obj = next((o for o in self.world["objects"] if o["id"] == target), None)
        if not (obj and obj["reachable"] and verb in self.world["capabilities"]
                and verb in obj["actions"]):
            failure = True
        observed = []
        if not failure:
            if verb == "toggle":
                self.world["revision"] += 1
                obj["active"] = not obj["active"]
            people = ["yining"] if self.fixture.get("solo") else ["player", "yining"]
            observed.append(dict(
                event_id=f'event_{req["turn_id"]}_{step}', actor="yining",
                target_id=target, action=verb, participants=people, active=obj["active"],
            ))
        return dict(
            protocol_version="1.0", profile_id=self.profile, session_id=req["session_id"],
            turn_id=req["turn_id"], plan_id=plan["plan_id"], action_id=action["action_id"],
            status="failed" if failure else "succeeded",
            reason_code="unreachable" if failure else "",
            world_revision=self.world["revision"], observed_events=observed, duration_ms=0,
        )


def evaluate(client, case: dict, mode: str, trial: int) -> dict:
    profile = f'{case["id"]}_{trial}'
    scenario = Session(client, profile, case.get("fixture", {}))
    expected = case["expected"]
    for text in case["given"]:
        scenario.run(text, "given")
    gold = []
    if "ref" in expected:
        # A historical question can require a superseded, still truthful preference.
        records = scenario.get("memories", history=True)["items"]
        gold = [m["id"] for m in records if m["status"] in ("active", "superseded")
                and f'{m["kind"]}/{m["value"]}' == expected["ref"]]
    probe = scenario.run(case["probe"], "probe")
    plan, trace = probe["plan"], probe["trace"]
    group = case["id"].split("-")[0]
    speech = plan["speech_before"]
    outputs = [f'{a["type"]}/{a["target_id"]}' for a in plan["actions"]]
    actions_ok = outputs == expected["actions"]
    text_ok = expected.get("contains", "") in speech
    checks = {"actions": actions_ok, "speech": text_ok}
    if "ref" in expected:
        checks["used_expected_id"] = bool(set(gold) & set(plan["memory_refs"]))
    if "preset" in expected:
        checks["expression"] = plan["expression"]["preset"] == expected["preset"]
    if "trust" in expected:
        probe["state"] = scenario.get("state")
        trust = probe["state"]["relationship"]["trust"]
        checks["trust"] = math.isclose(trust, expected["trust"], abs_tol=1e-5)
    if "preferences" in expected:
        current = scenario.get("memories")["items"]
        values = {m["value"] for m in current
                  if m["kind"] == "preference" and m["status"] == "active"}
        checks["merged"] = values == set(expected["preferences"])
    if expected.get("reject"):
        checks["rejected"] = not outputs and bool(trace["error"]) and "不到" in speech
    if "fail" in scenario.fixture:
        feedback = probe["feedback"]
        checks["failure_result"] = (
            len(feedback) == scenario.fixture["fail"]
            and feedback[-1]["receipt"]["status"] == "failed"
            and "沒能完成" in feedback[-1]["receipt"]["speech_after"]
        )
        current = scenario.get("memories")["items"]
        observed = {m["value"] for m in current if m["kind"] == "episode"}
        saved = {"book_01"} if mode != "NoMemory" and scenario.fixture["fail"] == 2 else set()
        checks["committed_only_successes"] = observed == saved
    if "fail" in scenario.fixture or expected.get("reject"):
        follow = scenario.run("你好", "recovery")["plan"]
        checks["recovered"] = not follow["actions"] and "歡迎" in follow["speech_before"]
    return dict(
        id=case["id"], group=group, trial=trial, mode=mode, gold=gold, checks=checks,
        expected=expected, passed=all(checks.values()), turns=scenario.turns,
    )


def percentile(values: list[float], p: float) -> float:
    return sorted(values)[math.ceil(p * len(values)) - 1]


def summarize(rows: list[dict]) -> dict:
    """Keep numerators and denominators. Exclude trials without an applicable target."""
    counts = Counter()
    denominators = Counter()
    timings = {"turn_ms": [], "prepare_ms": []}
    failures = []

    def count(metric, ok):
        counts[metric] += int(ok)
        denominators[metric] += 1

    for row in rows:
        probe = next(t for t in row["turns"] if t["phase"] == "probe")
        plan, trace, checks = probe["plan"], probe["trace"], row["checks"]
        count("scripts", row["passed"])
        count(row["group"], row["passed"])
        if not row["passed"]:
            failures.append({"id": row["id"], "trial": row["trial"],
                             "failed": [k for k, v in checks.items() if not v]})
        if "ref" in row["expected"]:
            count("gold_present", bool(row["gold"]))
            count("recall_at_k", bool(set(row["gold"]) & set(trace["retrieved"])))
            count("memory_usage", checks["used_expected_id"] and checks["speech"] and checks["actions"])
        if row["group"] == "UNKNOWN":
            false_claim = bool(plan["memory_refs"] or re.search(
                r"我記得|我們一起|我們曾|我和你|我們上次", plan["speech_before"]))
            count("false_memory", false_claim)
        if row["group"] in ("BOUNDARY", "FIRST"):
            count("persona_rules", row["passed"] and "主人" not in plan["speech_before"])
        if "expression" in checks:
            count("psychology_rules", checks["expression"] and checks.get("trust", True))
        if row["expected"]["actions"] or row["group"] == "WORLD":
            count("action_selection", checks["actions"])
        for key in ("rejected", "recovered"):
            if key in checks:
                count(key, checks[key])
        for t in row["turns"]:
            timings["turn_ms"].append(t["latency_ms"])
            timings["prepare_ms"].append(t["trace"]["retrieval_ms"])
            for step in t["feedback"]:
                success = step["result"]["status"] == "succeeded"
                count("simulated_execution", success)
                pre, post = t["plan"]["speech_before"], step["receipt"]["speech_after"]
                premature = bool(re.search("已經|完成了|我看到|我指的是|燈亮了|燈關了", pre))
                consistent = (bool(re.search("我看到|我指的是|燈亮了|燈關了", post))
                              if success else "沒能完成" in post)
                count("speech_action", consistent and not premature)
    rates = {key: {"count": value, "n": denominators[key],
                   "rate": round(value / denominators[key], 5)} for key, value in counts.items()}
    latency = {name: {"p50": percentile(vals, .5), "p95": percentile(vals, .95), "n": len(vals)}
               for name, vals in timings.items()}
    return {"metrics": rates, "latency": latency, "failures": failures}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--smoke", action="store_true", help="one trial per script, no output files")
    args = parser.parse_args()
    from yining_agent.providers import MockProvider
    from yining_agent.api import create_app

    dataset = json.loads(DATA.read_bytes())
    groups = Counter(case["id"].split("-")[0] for case in dataset)
    if (len(groups) != 6 or set(groups.values()) != {10}
            or len({c["id"] for c in dataset}) != 60):
        raise ValueError("expected 60 unique cases in six balanced groups")
    runs = 1 if args.smoke else 3
    report = {"manifest": manifest(), "trials": runs, "modes": {}}
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        archive = temp / "benchmark.traces.jsonl.gz"
        with gzip.open(archive, "wt", encoding="utf-8", newline="\n") as out:
            for mode in MODES:
                rows = []
                app = create_app(temp / f"{mode}.sqlite", mode=mode, source="mock_world", provider=MockProvider())
                with TestClient(app) as client:
                    for trial in range(1, runs + 1):
                        for case in dataset:
                            row = evaluate(client, case, mode, trial)
                            out.write(serialized(row) + "\n")
                            rows.append(row)
                summary = summarize(rows)
                report["modes"][mode] = summary
                print(mode, summary["metrics"]["scripts"], "failed IDs:",
                      sorted({entry["id"] for entry in summary["failures"]}), flush=True)
        if not args.smoke:
            RESULTS.mkdir(parents=True, exist_ok=True)
            (RESULTS / archive.name).write_bytes(archive.read_bytes())
            (RESULTS / "benchmark.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )


if __name__ == "__main__":
    main()
