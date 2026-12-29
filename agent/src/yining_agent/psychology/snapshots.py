"""Transactional event cursor. A snapshot is disposable and never replaces evidence."""
from hashlib import sha256
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import ValidationError

from ..memory.models import MemoryRecord, StrictModel
from ..story import DATES
from .models import PsychologicalState
from .insight import levels


@dataclass(frozen=True)
class ProfileSnapshot:
    """One transaction and one clock reading for all projections of a turn."""
    now: datetime
    rows: list[MemoryRecord]
    state: PsychologicalState

    @property
    def current(self) -> list[MemoryRecord]:
        return [m for m in self.rows if m.status in ("active", "unconfirmed")]


class Snapshot(StrictModel):
    version: Literal[1] = 1
    state: PsychologicalState
    changes: dict[str, float]
    day: int
    pending: dict[str, int]
    session: str
    turn: str


def fingerprint(config):
    reducer = f"v5|{DATES.recovery}|{DATES.edge}|{config.model_dump_json()}"
    return sha256(reducer.encode()).hexdigest()


def load(db, profile, config):
    cached = db.execute("SELECT cutoff,payload FROM mem_snapshots WHERE profile_id=? AND config=?",
                        (profile, config)).fetchone()
    if cached:
        try:
            return cached[0], Snapshot.model_validate_json(cached[1])
        except ValidationError:
            db.execute("DELETE FROM mem_snapshots WHERE profile_id=?", (profile,))
    return 0, None


def events_since(db, profile, cutoff):
    rows = db.execute("""SELECT rowid,payload FROM mem_records
        WHERE profile_id=? AND rowid>?
          AND json_extract(payload,'$.kind') IN ('reflection','relationship','episode','hypothesis')
          AND json_extract(payload,'$.status') IN ('active','unconfirmed')
        ORDER BY rowid DESC""", (profile, cutoff)).fetchall()
    return (rows[0][0] if rows else cutoff), [MemoryRecord.model_validate_json(row[1]) for row in rows]


def materialize(db, profile, store, updater, timeline, now):
    """Resume from a committed prefix, coalescing all same-turn records before applying decay."""
    store.expire(db, profile, now=now)
    config = fingerprint(updater.config)
    cutoff, prior = load(db, profile, config)
    end, records = events_since(db, profile, cutoff)
    if prior and not records:
        return prior.state if prior.state.model_affect else updater.decay(prior.state, now)
    if not records:
        return updater.initial(now)
    first = records[-1]
    if prior and (first.session_id, first.turn_id) == (prior.session, prior.turn):
        # A reflection can supersede the provisional appraisal of its own event.
        # Replay rather than applying two changes to the same observation.
        prior = None
        end, records = events_since(db, profile, 0)
    pending = {}
    if prior:
        pending = {m.id: (m, prior.pending[m.id]) for m in store.by_id(db, profile, prior.pending)}
    cursor = {"pending": pending, "day": prior.day if prior else 1}
    events = timeline(records, cursor)
    if not events and not prior:
        return updater.initial(now)
    state = prior.state if prior else updater.initial(events[0].timestamp)
    seen = dict.fromkeys(state.source_event_ids)
    state = state.model_copy(update={"source_event_ids": []})
    changes = prior.changes if prior else {}
    group = baseline = None
    for event in events:
        if event.event_id not in seen:
            # Capture only the final turn. Exclude elapsed time before the turn
            # and combine its relationship event and appraisal into one delta.
            if group != (event.session_id, event.turn_id):
                group = (event.session_id, event.turn_id)
                baseline = levels(updater.decay(state, event.timestamp))
            seen[event.event_id] = None
            state = updater.apply(state, event).model_copy(update={"source_event_ids": []})
    state = state.model_copy(update={"source_event_ids": list(seen)})
    if baseline is not None:
        changes = {key: value - baseline[key] for key, value in levels(state).items()}
    snapshot = Snapshot(state=state, changes=changes, day=cursor["day"], pending={k: day for k, (_, day) in pending.items()},
                        session=records[0].session_id, turn=records[0].turn_id)
    db.execute("""INSERT INTO mem_snapshots(profile_id, cutoff, config, payload) VALUES (?,?,?,?)
        ON CONFLICT(profile_id) DO UPDATE SET cutoff=excluded.cutoff, config=excluded.config,
        payload=excluded.payload""", (profile, end, config, snapshot.model_dump_json()))
    return state if state.model_affect else updater.decay(state, now)
