"""Export only typed, bounded measurements. Never serialize an original turn."""
import json
import sqlite3
from contextlib import closing
from math import isfinite

from yining_agent import timing
from yining_agent.save_library import VISIT


STEPS = (
    "budget_ms", "elapsed_ms", "pipeline_ms", "retrieval_ms", "source_ms", "interpret_ms",
    "first_content_ms", "draft_ms", "response_ms", "verify_ms", "state_update_ms",
    "audit_lead_ms", "preview_start_ms", "continuation_ms", "repairs", "stream_chunks",
    "input_ready_ms", "reviews_joined_ms", "voice_requested_ms", "readings_started_ms",
    "oral_draft_ms", "oral_review_ms", "oral_release_ms", "post_speech_budget_ms",
    *(stage + "_ms" for stage in sorted(timing.STAGES) if stage.endswith("_review")),
)
FLAGS = (
    "oral_finalized", "oral_conflict", "oral_late_revision",
    "input_review_overlap", "current_scope", "state_only_repair", "fact_list_recovered",
    "invalid_judgment", "source_recovered", "source_unavailable", "coverage_retry",
    "coverage_recovered", "coverage_unverified", "affect_recovered", "affect_unavailable",
    "audit_reused", "preview_ready_at_approval", "obsolete_audit_cancelled", "revision_context",
    *(stage + "_timeout_retry" for stage in sorted(timing.STAGES)),
)
CLIENT = ("recognition_ms", "queue_ms", "reaction_ms", "subtitle_ms", "playback_ms", "complete_ms")
ERRORS = frozenset({
    "http_400", "http_401", "http_403", "http_404", "http_422", "http_429", "RateLimited",
    "http_500", "http_502", "http_503", "http_504", "timeout", "ConnectError",
    "invalid_reading", "invalid_judgment", "ValidationError", "invalid_content",
    "incomplete_response", "unavailable_action", "wrong_speaker", "untrusted_speech",
    "unsupported_recollection", "unreliable_input", "RemoteProtocolError",
})


def error_kind(code):
    if not code:
        return "none"
    if isinstance(code, str):
        if code in ERRORS:
            return code
        if code.startswith("review_"):
            return "review_rejected"
    return "other"


def _numbers(data, names):
    if not isinstance(data, dict):
        return {}
    return {key: round(n, 2) for key in sorted(names)
            if type(n := data.get(key)) in (int, float) and 0 <= n <= 3600000 and isfinite(n)}


def summarize(trace):
    # All names, including nested stage names, come from our own schema.
    result = {"error": error_kind(trace.get("error")), "timings": _numbers(trace, STEPS)}
    for key, choices in (
        ("source", ("text", "asr")), ("flow", ("episodes", "classic")),
        ("review_path", ("continuity", "grounded", "scene", "independent")),
        ("reader_schedule", ("after_review", "parallel")),
        ("output", ("live", "json_object", "json_schema", "text")),
        ("effort", ("disabled", "none")), ("audit_mode", ("passive", "independent")),
        ("review_rescue", ("idle", "transport")), ("review_transport", ("original", "buffered")),
        ("generation_rescue", ("idle", "transport")), ("generation_transport", ("original", "spare")),
        ("binding_rescue", ("idle", "transport")), ("binding_transport", ("original", "buffered")),
    ):
        if trace.get(key) in choices:
            result[key] = trace[key]
    result["flags"] = [k for k in FLAGS if trace.get(k) is True]
    if trace.get("consistency") == "rebind":
        result["flags"].append("rebind")
    if trace.get("reading_retry_field"):
        result["flags"].append("reading_retry")
    for field in ("reference_issues", "review_attempts"):
        rows = trace.get(field)
        if isinstance(rows, list):
            for row in rows[:4]:
                if not isinstance(row, dict):
                    continue
                issue = row.get("issue")
                if issue in ("time", "owner", "unsupported", "missing", "premature", "echo", "ooc"):
                    flag = "review_" + issue
                    if flag not in result["flags"]:
                        result["flags"].append(flag)
    calls = trace.get("model_calls")
    if isinstance(calls, dict):
        result["model_calls"] = {k: _numbers(calls[k], timing.FIELDS)
                                 for k in sorted(timing.STAGES) if k in calls}
    client = trace.get("client")
    if isinstance(client, dict):
        result["unity"] = _numbers(client, CLIENT)
        if client.get("interrupted") is True:
            result["flags"].append("interrupted")
    return result


def _saved_turns(file):
    # Only fetch timing fields from traces. No prompts, profile, plan, transcript,
    # memory table, wall-clock time or turn identifier is included in a report.
    keys = (*STEPS, *FLAGS, "source", "flow", "output", "effort", "audit_mode", "error",
            "review_rescue", "review_transport", "generation_rescue", "generation_transport",
            "binding_rescue", "binding_transport", "review_path", "reader_schedule",
            "consistency", "reading_retry_field", "model_calls", "client", "reference_issues", "review_attempts")
    fields = ",".join(f"json_extract(trace, '$.{key}')" for key in keys)
    with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True, timeout=.25)) as db:
        db.execute("PRAGMA query_only=ON")
        rows = db.execute(f"SELECT started,{fields} FROM turns WHERE json_valid(trace) "
                          "AND json_extract(trace,'$.source') IN ('text','asr') "
                          "ORDER BY rowid DESC LIMIT 5")
        for started, *values in rows:
            if type(started) not in (int, float):
                continue
            data = dict(zip(keys, values))
            for k in FLAGS:
                data[k] = data[k] == 1
            for k in ("model_calls", "client", "reference_issues", "review_attempts"):
                if isinstance(data[k], str):
                    data[k] = json.loads(data[k])
            yield started, summarize(data)


def recent(runtime):
    runtime = runtime.resolve()
    slots = runtime / "player-saves"
    paths = [runtime / "chat.sqlite3", runtime / "local.sqlite3"]
    if slots.is_dir() and slots.resolve() == slots:
        paths += [p for p in slots.glob("visit-*.sqlite3") if VISIT.fullmatch(p.stem)]
    rows = []
    skipped = 0
    for path in paths:
        try:
            if path.is_file() and path.resolve() == path:
                rows.extend(_saved_turns(path))
        except (OSError, sqlite3.Error, ValueError, RecursionError):
            skipped += 1
    rows.sort(key=lambda pair: pair[0], reverse=True)
    return dict(recent=[row for _, row in rows[:5]], unreadable_saves=skipped)
