"""Run a fixed, synthetic conversation in a real Windows Unity build.

Run each visit in a separate interpreter and player. Set YINING_MODEL,
YINING_BASE_URL and YINING_API_KEY in the parent process only. Use a fresh
output directory; no user save, microphone, microphone fixture or TTS is used.

For the continuity runtime, set YINING_AGENT_RUNTIME=continuity,
YINING_LIVE_FORMAT=json_schema and YINING_STREAM_REVIEWS=1 in the parent
process. Check review_path in each export, not just the health endpoint.
For example, run "course.py run-a paired FullSystem 1 --pair print-A",
then repeat with day 2 in the same directory. Start each other arm in a new
directory. See continuity_pairs.json for the blinded review protocol.
"""
import argparse
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import sys
from threading import Thread
import time

import httpx
import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent/src"))
from yining_agent import episodes, adjudication
from yining_agent.api import create_app
from yining_agent.providers import configured_provider

PROFILE = "unity_probe"
PORT = 18765
BUILD = ROOT / "runtime/Windows"
TRACES = ("admission_verified", "unsupported_premise", "named_point_verified", "input_review_timeout_retry", "speech_review_timeout_retry", "response_timeout_retry",
          "player_choice_verified", "scene_source_verified", "interpretation_timeout_retry", "execution_check", "receipt_only", "event_corroborated", "event_confidence", "report_verified",
          "preference_request", "feeling_review", "feeling_route", "feeling_verified", "feeling_review_ms", "claim_scopes", "gesture_confirmed", "intent_review_ms", "requested_action", "action_authorized", "review_ground", "review_request", "action_check",
          "abstention_verified", "evidence_free_repair", "stance_review_ms", "phase", "error", "flow", "window", "pool_size", "claims", "fact_results", "input_scope",
          "event_check", "story_event", "relationship_delta", "operation", "confirmed_input",
          "review_path", "first_content_ms", "oral_draft_ms", "oral_review_ms", "oral_release_ms",
          "voice_requested_ms", "reader_schedule", "readings_started_ms", "input_ready_ms",
          "open_interests", "initiative_pause", "contextual_verified",
          "constraint", "retrieval_ms", "interpret_ms", "verify_ms", "input_review_ms", "response_ms",
          "speech_review_ms", "elapsed_ms", "repairs", "time_window", "speech_issue", "retrieved",
          "coverage_retry", "coverage_recovered", "coverage_failure", "affect_retry_field",
          "affect_recovered", "affect_unavailable", "reading_retry_field", "reading_failed_field",
          "mind_rejected", "invalid_claims", "incomplete_input", "ignored_optional", "invalid_judgment")


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def subset(row, keys):
    return {key: row[key] for key in keys if key in row}


def ref(value):
    return hashlib.sha256(value.encode()).hexdigest()[:12] if value else ""


def observe(model, faults, calls):
    """Log request settings only. Faults are opt-in and never used in the paired test."""
    events, complete = model.events, model._complete
    triggered = set()

    def classify(job, streaming):
        system = job["messages"][0]["content"]
        data = json.loads(job["messages"][1]["content"])
        actor = system.startswith((episodes.SPEAK, episodes.INITIATIVE, episodes.CONTACT))
        lane = ("reading" if system.startswith(episodes.READ) else
                "input_audit" if system.startswith(episodes.BOUNDARY + adjudication.INPUT) else
                "speech" if actor else "other")
        current = faults.get(data.get("player", ""))
        call = dict(lane=lane, stream=streaming, **subset(job, ("max_tokens", "max_completion_tokens",
                    "temperature", "top_p", "seed", "thinking", "reasoning_effort", "response_format")))
        calls.append(call)
        if current == "R1" and lane == "input_audit" and "truncated_optional" not in triggered:
            call["injection"] = "omission"
        elif current == "R1" and lane == "reading" and "invalid" in data:
            call["injection"] = "truncated_optional"
        elif current == "R2" and lane == "reading" and "invalid_axis" not in triggered:
            call["injection"] = "invalid_axis"
        elif current == "T3" and lane == "input_audit" and "audit_stall" not in triggered:
            call["injection"] = "audit_stall"
        elif current == "T0" and lane == "reading" and "stall_once" not in triggered:
            call["injection"] = "stall_once"
        elif current == "T1" and lane == "reading":
            # Keep the outage active across both attempts, so the original
            # hard timeout case still reaches the client recovery interface.
            call["injection"] = "timeout"
        fault = call.get("injection")
        if fault:
            triggered.add(fault)
        return fault, data

    def corrupt(raw, fault, data):
        if fault == "truncated_optional":
            return '{"new_facts":['
        row = json.loads(raw)
        if fault == "omission":
            row.update(coverage=False, omission=data["player"])
        if fault == "invalid_axis":
            row["appraisal"] = {"certainty": None}
        return json.dumps(row, ensure_ascii=False)

    async def streamed(job):
        fault, data = classify(job, True)
        if fault in ("timeout", "stall_once"):
            # Real task runs into the production request deadline.
            await asyncio.sleep(12)
        if fault:
            raw = "".join([token async for token in events(job)])
            yield corrupt(raw, fault, data)
        else:
            async for token in events(job):
                yield token

    async def once(job):
        fault, data = classify(job, False)
        if fault == "audit_stall":
            await asyncio.sleep(30)
            raise asyncio.TimeoutError
        raw = await complete(job)
        return corrupt(raw, fault, data) if fault else raw

    model.events, model._complete = streamed, once


@contextmanager
def endpoint(model, db, mode, evidence, advance):
    with socket.socket() as check:
        check.bind(("127.0.0.1", PORT))
    app = create_app(path=db, mode=mode, source="unity", provider=model, local_voice=False)
    if advance:
        store = app.state.core.store
        now = store.now
        # Advance only the experiment clock, never the computer's clock.
        baseline = now()
        clock = store.clock
        store.clock = lambda: clock() + timedelta(seconds=advance)
        assert store.now() >= baseline + timedelta(seconds=advance)

    @app.middleware("http")
    async def before_erasure(request, call_next):
        # The journal intentionally erases previous plans on correction/clear.
        # Keep only the experiment's allow-listed records outside the game.
        if request.method in ("PATCH", "POST") and request.url.path.startswith("/v1/memories/"):
            evidence.update(collect(db))
        return await call_next(request)

    config = uvicorn.Config(app, host="127.0.0.1", port=PORT, log_config=None, access_log=False,
                            log_level="error", proxy_headers=False, ws="none", timeout_graceful_shutdown=3)
    server = uvicorn.Server(config)
    thread = Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(140):
            if server.started:
                break
            time.sleep(.05)
        assert server.started
        with httpx.Client(base_url=f"http://127.0.0.1:{PORT}", trust_env=False, timeout=8) as c:
            health = c.get("/health").raise_for_status().json()
            assert health["mode"] == mode and health["source"] == "unity" and health["flow"] == "episodes"
            yield c
    finally:
        server.should_exit = True
        thread.join(10)
        assert not thread.is_alive()


def snapshot(c):
    def get(route):
        return c.get("/v1/" + route, params={"profile_id": PROFILE}).raise_for_status().json()
    entries = []
    for item in get("memories")["items"]:
        row = subset(item, ("kind", "key", "value", "day", "source_kind", "status", "object_ids"))
        row.update(ref=ref(item["id"]))
        if item.get("expires_at"):
            row["temporary"] = True
        if item.get("binding"):
            row["subject"] = item["binding"].get("subject")
        entries.append(row)
    insight = get("state/insight")
    return dict(memory=entries, events=insight["events"], attitude=insight["attitude"],
                gauges={g["key"]: g["value"] for g in insight["gauges"]})


def collect(db):
    with sqlite3.connect(db) as sql:
        rows = sql.execute("SELECT turn,trace,plan FROM turns ORDER BY rowid").fetchall()
        records = {}
        for turn, trace, plan in rows:
            if not trace or not plan:
                continue
            data, proposal = json.loads(trace), json.loads(plan)
            trace = subset(data, TRACES)
            trace["retrieved"] = [ref(value) for value in trace.get("retrieved", [])]
            receipts = []
            for state, receipt in sql.execute("SELECT state,receipt FROM steps WHERE turn=? ORDER BY step", (turn,)):
                ack = json.loads(receipt) if receipt else {}
                receipts.append(dict(state=state, **subset(ack, ("speech_after", "reason_code", "accepted"))))
            records[turn] = dict(reply=proposal["speech_before"], refs=[ref(i) for i in proposal["memory_refs"]],
                                 actions=[subset(a, ("type", "target_id")) for a in proposal["actions"]],
                                 expression=proposal["expression"], tone=proposal["speech_style"]["tone"],
                                 trace=trace, receipts=receipts)
    return records


def player_cases(cases):
    # COURSE_IDLE observations and control commands don't advance the player index.
    return [row for row in cases if row[1] not in ("!absent", "!correct", "!clear", "!idle")
            and not row[1].startswith("!quiet ")]


def result(db, text, cases, records, previous):
    turns, flags = [], []
    records.update(collect(db))
    for old in previous:
        records.pop(old, None)
    for line in text.splitlines():
        if "COURSE_TURN " in line:
            row = json.loads(line.split("COURSE_TURN ", 1)[1])
            turn = row.pop("turn")
            key, prompt, expected = cases[len(turns)]
            rec = records.pop(turn, {})
            turns.append(dict(case=key, input=prompt.removeprefix("!hide "), expected=expected,
                              unity=row, **rec))
        elif re.match(r"^COURSE_(EDIT|CLEAR|ABSENT|END) ", line):
            flags.append(line)
    return dict(turns=turns, controls=flags, background=list(records.values()))


def visit(path, mode, day, cases, fault, factory=configured_provider, advance=0):
    path.mkdir(parents=True, exist_ok=True)
    dest = path / f"day{day}.json"
    if dest.exists() or (day == 1 and (path/"isolated.db").exists()):
        raise FileExistsError("Choose a fresh experiment directory")
    db = path/"isolated.db"
    if day > 1 and not db.exists():
        raise ValueError("Missing preceding visit")
    out = BUILD/"Evidence"
    out.mkdir(exist_ok=True)
    script = out/"visit.txt"
    model = factory()
    assert model.episodes and model.output == "live"
    model.notes = True
    calls = []
    observe(model, {t:k for k,t,_ in cases} if fault else {}, calls)
    session = dict(mode=mode, day=day, started=datetime.now(timezone.utc).isoformat(),
                   model=model.model, notes=model.notes, fault_injection=fault,
                   source="Windows Unity / text / subtitles", calls=calls)
    log = path/f"day{day}.log"
    try:
        evidence = {}
        previous = set(collect(db)) if day > 1 else set()
        session["clock_offset_seconds"] = advance
        with endpoint(model, db, mode, evidence, advance) as c:
            session["initial"] = snapshot(c)
            script.write_text("\n".join(t for k,t,_ in cases), encoding="utf-8")
            args = [str(BUILD/"Yining.exe"), "-force-d3d11", "-screen-fullscreen", "0",
                    "-screen-width", "1024", "-screen-height", "576", "--no-mic", "--subtitles",
                    "--yining-probe", "course", "-logFile", str(log.resolve())]
            clean = {k:v for k,v in os.environ.items() if not k.upper().startswith(("OPENAI_", "YINING_", "AZURE_"))}
            start = time.time()
            info = subprocess.STARTUPINFO()
            info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            info.wShowWindow = 0
            game = subprocess.run(args, env=clean, cwd=ROOT, timeout=430, startupinfo=info)
            session["exit"] = game.returncode
            session["final"] = snapshot(c)
            for png in out.glob("step-*.png"):
                if png.stat().st_mtime >= start-1:
                    (path/f"day{day}-{png.name}").write_bytes(png.read_bytes())
        text = log.read_text(encoding="utf-8",errors="replace")
        main = player_cases(cases)
        session.update(result(db, text, main, evidence, previous))
        session["ended"] = datetime.now(timezone.utc).isoformat()
        write(dest,session)
        print(path.name,mode,day,session["exit"],session["controls"],flush=True)
        for row in session["turns"]:
            print(row["case"], row.get("trace",{}).get("error"),row["unity"]["state"],
                  row["unity"]["target"],row["unity"]["status"],flush=True)
        assert game.returncode == 0 and len(session["turns"]) == len(main)
    finally:
        script.unlink(missing_ok=True)
        if hasattr(model, "close"):
            model.close()


def main(factory=configured_provider):
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("suite", choices=["cases", "failures", "continuity", "paired"])
    p.add_argument("mode", choices=["FullSystem", "NoMemory"])
    p.add_argument("day", type=int)
    p.add_argument("--pair", help="paired only: print-A, print-B, permission-A or permission-B")
    args = p.parse_args()
    if args.suite == "paired":
        pairs = json.loads(Path(__file__).with_name("continuity_pairs.json").read_bytes())["pairs"]
        name, _, arm = (args.pair or "").rpartition("-")
        if name not in pairs or arm not in ("A", "B"):
            p.error("select a valid --pair for the paired suite")
        suite = [pairs[name][arm], pairs[name]["return"]]
    else:
        if args.pair:
            p.error("--pair requires the paired suite")
        tests = Path(__file__).resolve().parent.parent/"datasets"/(args.suite+".json")
        suite = json.loads(tests.read_bytes())
    if not 1 <= args.day <= len(suite):
        raise ValueError("Unknown day")
    visit(args.folder.resolve(), args.mode, args.day, suite[args.day-1], args.suite == "failures", factory,
          advance=46800 if args.suite == "continuity" and args.day >= 3 else 0)


if __name__ == "__main__":
    main()
