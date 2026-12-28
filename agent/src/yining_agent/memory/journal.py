"""Consent-scoped input awaiting review. Never a source of facts or prompt history.

Stage in the turn admission transaction. Claim in a short write transaction,
perform review outside SQLite, then consume the lease and apply its verified
changes in one transaction. A rollback leaves the lease recoverable.
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from sqlite3 import Connection
from uuid import uuid4

from .db import ensure_session


MAX_AGE_SECONDS = 24 * 60 * 60
MAX_PENDING = 128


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
    row = db.execute("""SELECT j.* FROM mem_input_journal j JOIN turns t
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
    return Job(row["profile_id"], row["session_id"], row["turn_id"], row["date_number"],
               row["text"], row["source"], datetime.fromtimestamp(row["created"], timezone.utc),
               row["attempts"] + 1, token)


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


def retry(db: Connection, job: Job, now: datetime, *, suspend=False) -> bool:
    """Back off transient failures without discarding the sole source on attempt exhaustion."""
    delay = MAX_AGE_SECONDS if suspend else min(3600, 2 ** min(12, job.attempts))
    return bool(db.execute("""UPDATE mem_input_journal SET token=NULL, available=?
                              WHERE profile_id=? AND turn_id=? AND token=? AND available>? AND created>?""",
                           (now.timestamp() + delay, *_lease(job, now))).rowcount)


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
