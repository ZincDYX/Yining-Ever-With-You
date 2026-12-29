"""Consent-scoped input awaiting review. Never a source of facts or prompt history.

Stage in the turn admission transaction. Claim in a short write transaction,
perform review outside SQLite, then consume the lease and apply its verified
changes in one transaction. A rollback leaves the lease recoverable.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from sqlite3 import Connection
from uuid import uuid4

from .db import ensure_session


MAX_AGE_SECONDS = 24 * 60 * 60
MAX_PENDING = 128


def question_only(read, source, text: str) -> bool:
    """Both readers must agree, including coverage of every original clause."""
    from .proofs import source_units

    if (not source or not source.questions or source.disclosures or source.continuations
            or source._report or source._pending_report or source.premise
            or source.presentation == "show" or read.who != "question"
            or read.confidence < .88 or read.facts or read.event != "none" or read.link
            or read.action != "none" or read.target or read.page != "none"
            or read.plan[0] != "none" or read.plan_execution):
        return False
    return [span for _, span in source.questions] == list(source_units(text).values())


@dataclass(frozen=True)
class Job:
    profile_id: str
    session_id: str
    turn_id: str
    date_number: int
    text: str = field(repr=False)
    source: str
    created_at: datetime
    attempts: int
    token: str = field(repr=False)
    remaining: tuple[str, ...] | None = None
    rejected: tuple[str, ...] = ()
    require_owner: bool = False


def purge(db: Connection, profile: str | None = None, *, keep: str = "") -> None:
    """Consent withdrawal or edits invalidate outstanding leases, including retries."""
    if profile is None:
        db.execute("DELETE FROM mem_input_journal")
    else:
        db.execute("DELETE FROM mem_input_journal WHERE profile_id=? AND turn_id<>?", (profile, keep))


def _expire(db, now):
    db.execute("DELETE FROM mem_input_journal WHERE created<=?", (now.timestamp() - MAX_AGE_SECONDS,))


def pending(db: Connection, profile: str, turn_id: str) -> bool:
    return db.execute("SELECT 1 FROM mem_input_journal WHERE profile_id=? AND turn_id=?",
                      (profile, turn_id)).fetchone() is not None


def stage(db: Connection, req, now: datetime, *, enabled: bool) -> bool:
    """Keep only admitted, non-private words. Never store audio, world state or model output."""
    from ..acting import safe_text

    utterance = req.input
    if (not enabled or utterance.source not in ("text", "asr")
            or not 1 <= len(utterance.text) <= 600 or "\x00" in utterance.text
            or (utterance.confidence is not None and utterance.confidence < .7)
            or not safe_text(utterance.text)):
        return False
    _expire(db, now)
    scope = req.profile_id, req.session_id, req.turn_id, req.date_number
    if not db.execute("""SELECT 1 FROM turns WHERE profile=? AND session=? AND turn=?
                         AND date_number=? AND request=? AND status='pending'""",
                      (*scope, req.request_id)).fetchone():
        return False
    count = db.execute("SELECT COUNT(*) FROM mem_input_journal WHERE profile_id=?",
                       (req.profile_id,)).fetchone()[0]
    if count >= MAX_PENDING:
        return False
    ensure_session(db, req.profile_id, req.session_id)
    return bool(db.execute("""INSERT INTO mem_input_journal
        (profile_id,session_id,turn_id,date_number,source,text,created,available)
        VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(profile_id,turn_id) DO NOTHING""",
        (*scope, utterance.source, utterance.text, now.timestamp(), now.timestamp())).rowcount)


def discard(db: Connection, req) -> bool:
    """Foreground review is complete. Remove the raw input before closing the turn."""
    return bool(db.execute("""DELETE FROM mem_input_journal WHERE profile_id=? AND session_id=?
                              AND turn_id=? AND date_number=? AND attempts=0""",
                           (req.profile_id, req.session_id, req.turn_id, req.date_number)).rowcount)


def _unmapped_veto(trace):
    return any("unconfirmed" in (trace.get(key) or ())
               for key in ("claims", "initial_claims", "supplement_status"))


def _incomplete(trace):
    return bool(trace.get("incomplete_bindings")) or any(
        "unbound" in (trace.get(key) or ()) for key in ("claims", "initial_claims", "supplement_status"))


def restrict_pending(db: Connection, req, trace) -> bool:
    """Narrow recovery rights before closing the turn in this transaction."""
    from .proofs import source_units

    rejected = trace.get("rejected_units") or []
    gaps = trace.get("incomplete_bindings") or []
    if not rejected and not gaps and _unmapped_veto(trace):
        return False
    # Even if every clause remains eligible, save a non-null checkpoint
    # when proof was missing. An empty extraction cannot erase this source.
    if not rejected and not _incomplete(trace):
        return True
    units = source_units(req.input.text)
    if not set(rejected).union(gaps).issubset(units):
        return False
    key = (req.profile_id, req.session_id, req.turn_id, req.date_number)
    row = db.execute("""SELECT remaining FROM mem_input_journal
                        WHERE profile_id=? AND session_id=? AND turn_id=? AND date_number=?
                        AND attempts=0 AND token IS NULL""", key).fetchone()
    if not row:
        return False
    prior = _remaining(row[0], None)
    keep = [u for u in units if u not in rejected and (prior is None or u in prior)]
    if not keep:
        return False
    return bool(db.execute("""UPDATE mem_input_journal SET remaining=?
                              WHERE profile_id=? AND session_id=? AND turn_id=? AND date_number=?
                              AND attempts=0 AND token IS NULL""", (json.dumps(keep), *key)).rowcount)


def checkpoint(store, req, trace):
    """Persist restrictions before optional work can be interrupted, never an approval."""
    limits = {key: trace[key] for key in (
        "rejected_units", "incomplete_bindings", "occurrence_gap", "report_binding", "version_review"
    ) if key in trace}
    if not limits and not (_unmapped_veto(trace) or _incomplete(trace)):
        return
    if _incomplete(trace) and not limits.get("incomplete_bindings"):
        limits["claims"] = ["unbound"]
    with store.transaction() as db:
        current = db.execute("""UPDATE turns SET trace=? WHERE profile=? AND session=? AND turn=?
                                AND date_number=? AND request=? AND status='pending'""",
                             (json.dumps(limits), req.profile_id, req.session_id, req.turn_id,
                              req.date_number, req.request_id))
        if current.rowcount and (limits.get("report_binding") == "rejected"
                                 or limits.get("version_review") is False
                                 or not restrict_pending(db, req, trace)):
            discard(db, req)


def _remaining(value, trace):
    """A corrupt or empty checkpoint must not reopen already adjudicated clauses."""
    try:
        if value is None:
            # Old versions did not distinguish vetoed facts from missing
            # facts. Without coordinates, no part can be reopened safely.
            legacy = json.loads(trace) if trace else {}
            if not isinstance(legacy, dict) or _unmapped_veto(legacy) or legacy.get("rejected_units"):
                return ()
            return None
        items = json.loads(value)
    except (TypeError, ValueError):
        return ()
    if not isinstance(items, list) or not all(isinstance(u, str) for u in items):
        return ()
    return tuple(items)


def _limits(trace):
    """Only use stored denials to shrink authority, never to grant a citation."""
    try:
        data = json.loads(trace) if trace else {}
        denied = data.get("rejected_units", [])
        require_owner = _incomplete(data)
    except (ValueError, TypeError, AttributeError):
        return None, False
    if not isinstance(denied, list) or not all(isinstance(k, str) for k in denied):
        return None, False
    return tuple(denied), require_owner


def claim(db: Connection, now: datetime, *, profile: str | None = None, turn_id: str | None = None,
          lease_seconds: float = 60) -> Job | None:
    """An expired lease is available again even after an abrupt process exit."""
    if not lease_seconds > 0 or turn_id is not None and profile is None:
        raise ValueError("invalid_claim_scope")
    _expire(db, now)
    filters = ""
    args = [now.timestamp()]
    if profile is not None:
        filters += " AND j.profile_id=?"
        args.append(profile)
    if turn_id is not None:
        filters += " AND j.turn_id=?"
        args.append(turn_id)
    # Store transactions use BEGIN IMMEDIATE. The selection and lease update
    # are one writer section, with no model calls or awaits inside it.
    row = db.execute("""SELECT j.*,t.trace FROM mem_input_journal j JOIN turns t
          ON t.profile=j.profile_id AND t.turn=j.turn_id AND t.session=j.session_id
          AND t.date_number=j.date_number
          WHERE t.status IN ('done','closed','cancelled','timed_out') AND j.available<=?"""
        + filters + " ORDER BY j.available,j.rowid LIMIT 1", args).fetchone()
    if not row:
        return None
    token = uuid4().hex
    db.execute("""UPDATE mem_input_journal SET token=?,available=?,attempts=attempts+1
                  WHERE profile_id=? AND turn_id=?""",
               (token, now.timestamp() + lease_seconds, row["profile_id"], row["turn_id"]))
    remaining = _remaining(row["remaining"], row["trace"])
    rejected, require_owner = _limits(row["trace"])
    if rejected is None or rejected and set(rejected).intersection(remaining or ()):
        remaining = ()
    return Job(row["profile_id"], row["session_id"], row["turn_id"], row["date_number"],
               row["text"], row["source"], datetime.fromtimestamp(row["created"], timezone.utc),
               row["attempts"] + 1, token, remaining, rejected or (), require_owner)


def _lease(job, now):
    return job.profile_id, job.turn_id, job.token, now.timestamp(), now.timestamp() - MAX_AGE_SECONDS


def consume(db: Connection, job: Job, now: datetime) -> bool:
    """Only a current lease can authorize a write in this same transaction."""
    return bool(db.execute("""DELETE FROM mem_input_journal WHERE profile_id=? AND turn_id=?
                              AND token=? AND available>? AND created>?""", _lease(job, now)).rowcount)


def current(db: Connection, job: Job, now: datetime) -> bool:
    """Recheck permission before a second outbound review, without consuming the task."""
    return db.execute("""SELECT 1 FROM mem_input_journal WHERE profile_id=? AND turn_id=?
                        AND token=? AND available>? AND created>?""", _lease(job, now)).fetchone() is not None


def retry(db: Connection, job: Job, now: datetime, *, suspend=False, remaining=None) -> bool:
    """Back off transient failures without discarding the sole source on attempt exhaustion."""
    delay = MAX_AGE_SECONDS if suspend else min(3600, 2 ** min(12, job.attempts))
    checkpoint = None
    if remaining is not None:
        from .proofs import source_units

        allowed = job.remaining if job.remaining is not None else source_units(job.text)
        if not remaining or len(set(remaining)) != len(remaining) or not set(remaining).issubset(allowed):
            raise ValueError("invalid_review_scope")
        checkpoint = json.dumps(remaining)
    return bool(db.execute("""UPDATE mem_input_journal SET token=NULL, available=?,
                              remaining=coalesce(?,remaining)
                              WHERE profile_id=? AND turn_id=? AND token=? AND available>? AND created>?""",
                           (now.timestamp() + delay, checkpoint, *_lease(job, now))).rowcount)


def postpone(db: Connection, job: Job, now: datetime, *, seconds: float) -> bool:
    """Release a live lease without counting lack of capacity as a bad verdict.

    The source's original timestamp remains the hard expiry. The lease token
    makes returning the attempt idempotent under cancellation and shutdown.
    """
    if not seconds > 0:
        raise ValueError("invalid_pause")
    return bool(db.execute("""UPDATE mem_input_journal SET token=NULL, available=?, attempts=attempts-1
                              WHERE profile_id=? AND turn_id=? AND token=? AND available>? AND created>?
                              AND attempts>0""",
                           (now.timestamp() + min(seconds, MAX_AGE_SECONDS), *_lease(job, now))).rowcount)
