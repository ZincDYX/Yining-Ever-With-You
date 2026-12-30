"""Rebuild psychological state from remaining evidence, including after deletion."""

import json
from datetime import timedelta
from sqlite3 import Connection

from ..contracts import CATALOG
from ..memory import MemoryRecord, MemoryStore, Mode
from ..memory.store import _id, _receipt, _remember, _write
from .evidence import HYPOTHESES, LABELS, appraise, classify
from .models import DEFAULT, Appraisal, Expression, PsychologicalState, PsychologyConfig
from .update import StateUpdater
from .snapshots import ProfileSnapshot, materialize


def is_scene_target(target):
    return target in CATALOG or target in ("book", "comic")


def needs_receipt(promise):
    """A concrete in-world commitment can be closed only by observed execution."""
    return promise.key == "next_unresolved" or is_scene_target(promise.key.removeprefix("next_"))


def _single(open_items, record, day):
    """Only uniquely scoped evidence can discharge one earlier commitment."""
    if record.linked and not record.observation and not record.related_event_ids:
        return None
    matches = []
    for key, (promise, start) in open_items.items():
        if promise.key.startswith("next_") and day <= start:
            continue
        target = promise.key.removeprefix("next_")
        if record.observation:
            if target == "comic":
                if record.value != target or record.key != "read_pages":
                    continue
            elif (target not in ("commitment", "book", record.value)
                  or record.value not in ("book_01", "book_02") or record.key != "inspect"
                  or not {"yining", "player"} <= set(record.observation.participants)):
                continue
        elif record.value == "fulfillment" and needs_receipt(promise):
            continue
        elif record.related_event_ids and key not in record.related_event_ids:
            continue
        matches.append(key)
    return matches[0] if len(matches) == 1 else None


def _timeline(records: list[MemoryRecord], cursor=None) -> list[Appraisal]:
    events = []
    pending = cursor["pending"] if cursor else {}
    day = cursor["day"] if cursor else 1
    # Preserve insertion order for equal timestamps and clock rollbacks.
    for m in reversed(records):
        if m.perspective:
            p = m.perspective
            # Appraisal and objective events are separate. Model estimates can
            # change affect but cannot manufacture a breach or an obligation.
            appraisal = dict(relationship_relevance=p.relevance, goal_congruence=p.valence,
                             certainty=p.certainty, perceived_responsibility=p.agency,
                             coping_potential=p.coping, intensity=p.intensity,
                             perceived_threat=p.threat, evaluated=True, feeling=p.feeling, beside=p.beside,
                             reliability=p.reliability, repairs_threat=p.repairs_threat)
            if events and events[-1].turn_id == m.turn_id and events[-1].session_id == m.session_id:
                # Keep the verified event and its references. Replace all of the
                # default evaluation dimensions rather than applying emotion twice.
                events[-1] = events[-1].model_copy(update=appraisal)
            else:
                events.append(Appraisal(
                    event_id=m.id, kind="impression", source_kind=m.source_kind, source_ref=m.source_ref,
                    timestamp=m.created_at, session_id=m.session_id, turn_id=m.turn_id,
                    evidence_refs=[m.id], relation_threat="none", status="unconfirmed", **appraisal))
        elif m.kind == "episode" and m.observation:
            match = _single(pending, m, day)
            if match:
                events.append(appraise(m, "fulfillment", match))
                del pending[match]
            else:
                events.append(appraise(m, "shared"))
        elif m.kind in ("relationship", "hypothesis") and not m.is_statement and m.value in LABELS:
            if m.value == "overnight":
                day += 1
            if m.value == "promise":
                pending[m.id] = (m, day)
            if m.value in ("fulfillment", "breach"):
                match = _single(pending, m, day)
                if match:
                    events.append(appraise(m, m.value, match))
                    del pending[match]
                    continue
                if m.value == "fulfillment":
                    continue
            events.append(appraise(m, m.value))
    if cursor is not None:
        cursor["day"] = day
    return events


def verified_records(records, timeline=None):
    """Hide obsolete reported completions without deleting the original save."""
    claims = {m.id for m in records if m.kind == "relationship" and m.value == "fulfillment"
              and m.status == "active"}
    if not claims:
        return records
    if timeline is None:
        timeline = _timeline([m for m in records if m.status in ("active", "unconfirmed")])
    claims.difference_update(event.event_id for event in timeline if event.kind == "fulfillment")
    return [m for m in records if m.id not in claims]


def relationship_statuses(records):
    """Project confirmed relationships before ranking, prompt limits or consent redaction."""
    issues = [m for m in records if m.kind == "relationship" and m.status == "active"
              and m.source_kind != "date" and m.value in LABELS]
    addressed = {ref for m in issues if m.value == "apology" for ref in m.related_event_ids}
    # Only promises require matching receipts in order. Impressions and hypotheses
    # cannot close a promise, so do not replay every feeling to rebuild this index.
    timeline = []
    if any(m.value == "promise" for m in issues):
        timeline = _timeline([m for m in records if m.status == "active"
                              and (m.kind == "relationship" or m.observation)])
    closed = {ref for e in timeline if e.kind in ("fulfillment", "breach") for ref in e.evidence_refs[1:]}
    statuses = {}
    for m in verified_records(issues, timeline):
        if m.value == "promise":
            statuses[m.id] = "closed" if m.id in closed else "open"
        elif m.value in ("breach", "betrayal", "breakup", "mistake", "disclosure"):
            statuses[m.id] = "acknowledged" if m.id in addressed else "unresolved"
        else:
            statuses[m.id] = "observed"
    return statuses


def open_issues(records):
    """Return the complete set before any presentation or context limit."""
    statuses = relationship_statuses(records)
    return [m for m in records if statuses.get(m.id) in ("open", "unresolved")]


def unresolved(records, *, notes=False):
    """Preserve the newest of each open issue type and its original chronology."""
    pending = open_issues(records)
    if len(pending) > 6:
        anchors = {m.value: m.id for m in reversed(pending)}
        retained = set(anchors.values()) | {pending[-1].id}
        for m in pending:
            if len(retained) == 6:
                break
            retained.add(m.id)
        pending = [m for m in pending if m.id in retained]
    views = {(m.session_id, m.turn_id): m.perspective for m in records if m.perspective}
    result = []
    for row in pending:
        view = views.get((row.session_id, row.turn_id))
        result.append(dict(event=row.value, target=row.key, day=row.day or (view.date if view else None),
                           source=row.testimony(view, consent=notes) or row.content,
                           concern=view.open_question if view and notes else ""))
    return result


class Psychology:
    def __init__(self, store: MemoryStore, config: PsychologyConfig = DEFAULT):
        self.store = store
        self.config = config
        self.updater = StateUpdater(config)

    def events(self, db: Connection, profile_id: str) -> list[Appraisal]:
        """Return the validated, replayable evidence sequence in insertion order."""
        return _timeline(self.store.list(db, profile_id))

    def state(self, db: Connection, profile_id: str) -> PsychologicalState:
        return materialize(db, profile_id, self.store, self.updater, _timeline, self.store.now())

    def snapshot(self, db: Connection, profile_id: str, *, blind=False) -> ProfileSnapshot:
        now = self.store.now()
        if blind:
            return ProfileSnapshot(now, [], self.updater.initial(now))
        # Expiration may invalidate both a quote and its psychological snapshot.
        # Settle it exactly once before projecting any evidence for this turn.
        state = materialize(db, profile_id, self.store, self.updater, _timeline, now)
        return ProfileSnapshot(now, self.store.context(db, profile_id, expire=False), state)

    def express(self, state: PsychologicalState) -> Expression:
        """Project a snapshot to a presentation request without changing it."""
        return self.updater.policy.choose(state)

    def record(self, db: Connection, profile_id: str, session_id: str, turn_id: str,
               text: str, mode: Mode = "FullSystem", *, story_event=None, topic="", parent=None,
               interpret_text=True, contested=False, linked=False, day=0, event_quote="",
               testimony="") -> MemoryRecord | None:
        """Admit at most one appraisal event per turn, independently of the quoted testimony."""
        if mode not in ("NoMemory", "NaiveMemory", "StructuredMemory", "FullSystem"):
            raise ValueError("unknown_memory_mode")
        persist = mode == "FullSystem"
        now = self.store.now()
        ref = json.dumps([session_id, turn_id])
        if persist and _receipt(db, profile_id, "psych", ref):
            return None
        kind = story_event or (classify(text) if interpret_text else None)
        if kind is None and not testimony:
            return None
        if persist and kind in ("denial", "apology", "clarification", "fulfillment"):
            records = self.store.list(db, profile_id)
            if kind == "denial" and not contested and not linked:
                issue = next((m for m in records if m.kind in ("relationship", "hypothesis")
                              and m.value in ("betrayal", "attraction", "denial")), None)
                if not issue or issue.value == "denial":
                    return None
                self.store.delete(db, profile_id, issue.id)
            if kind == "apology" and linked:
                if relationship_statuses(records).get(parent) != "unresolved":
                    return None
            elif kind == "apology":
                last = next((m for m in records if m.kind == "relationship" and m.value in (
                    "breach", "betrayal", "breakup", "mistake", "apology", "clarification", "denial")), None)
                if not last or last.value not in ("breach", "betrayal", "breakup", "mistake"):
                    return None
                parent = last.id
            if kind == "clarification" and not contested and not linked:
                # Only retract the nearest open issue. A denial never erases world evidence.
                issue = next((m for m in records if m.kind in ("relationship", "hypothesis")
                              and m.value in ("uncertainty", "breach", "clarification")), None)
                if not issue or issue.value == "clarification":
                    return None
                self.store.delete(db, profile_id, issue.id)
        hypothesis = kind in HYPOTHESES
        lifetime = self.config.time_seconds.hypothesis_lifetime
        quote = (event_quote if linked and kind != "overnight" and len(event_quote) <= 96
                 and event_quote in text else "")
        if (persist and linked and (hypothesis or kind is None) and not contested
                and testimony.strip() and len(testimony) <= 96 and text.count(testimony) == 1):
            # We heard the words. Their implications are a separate, expiring
            # hypothesis. Never copy its label, target or scores into evidence.
            statement = MemoryRecord(
                id=_id(), profile_id=profile_id, session_id=session_id, turn_id=turn_id,
                kind="relationship", key="testimony", value="statement", linked=True, day=day,
                event_quote=testimony, content="玩家的第一人稱陳述",
                created_at=now, updated_at=now, valid_from=now, confidence=1, importance=.7,
                source_kind="attributed_user_statement", source_ref=turn_id,
            )
            _write(db, statement, "ADD", session_id, turn_id)
            if kind is None:
                _remember(db, profile_id, "psych", ref, statement.id)
                return statement
            parent = statement.id
        if kind is None:
            return None
        m = MemoryRecord(
            id=_id(), profile_id=profile_id, session_id=session_id, turn_id=turn_id,
            kind="hypothesis" if hypothesis else "relationship",
            key=topic or ("commitment" if kind in ("promise", "fulfillment", "breach") else "context"),
            related_event_ids=[parent] if parent else [], day=day, linked=linked,
            event_quote="" if hypothesis else quote,
            value=kind, content=LABELS[kind], created_at=now, updated_at=now, valid_from=now,
            expires_at=now + timedelta(seconds=lifetime) if hypothesis else None,
            status="unconfirmed" if hypothesis else "active", confidence=0.2 if hypothesis else 1,
            importance=0.7, source_ref=turn_id,
            source_kind="hypothesis" if hypothesis else "date" if kind == "overnight" else "attributed_user_statement",
        )
        if persist:
            if kind == "fulfillment":
                # The full replay, never a truncated UI projection, decides
                # whether the proposal uniquely closes an earlier promise.
                events = _timeline([m, *records])
                if not events or events[-1].event_id != m.id:
                    return None
                m = m.model_copy(update={"related_event_ids": events[-1].evidence_refs[1:]})
            _write(db, m, "ADD", session_id, turn_id)
            _remember(db, profile_id, "psych", ref, m.id)
        return m

    def react(self, db: Connection, profile_id: str, session_id: str, turn_id: str,
              text: str, mode: Mode = "FullSystem", **details) -> PsychologicalState:
        """For standalone events. Ablations never consult or update stored history."""
        m = self.record(db, profile_id, session_id, turn_id, text, mode, **details)
        if mode == "FullSystem":
            return self.state(db, profile_id)
        state = self.updater.initial(m.created_at if m else self.store.now())
        for event in _timeline([m] if m else []):
            state = self.updater.apply(state, event)
        return state
