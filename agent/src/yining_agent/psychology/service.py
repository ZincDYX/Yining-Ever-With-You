"""Rebuild psychological state from remaining evidence, including after deletion."""

import json
from datetime import timedelta
from sqlite3 import Connection

from ..memory import MemoryRecord, MemoryStore, Mode
from ..memory.store import _id, _receipt, _remember, _write
from .evidence import LABELS, appraise, classify
from .models import DEFAULT, Appraisal, Expression, PsychologicalState, PsychologyConfig
from .update import StateUpdater


def _timeline(records: list[MemoryRecord]) -> list[Appraisal]:
    events = []
    commitment = None
    # Preserve insertion order for equal timestamps and clock rollbacks.
    for m in reversed(records):
        if m.perspective:
            p = m.perspective
            # Appraisal and objective events are separate. Model estimates can
            # change affect but cannot manufacture a breach or an obligation.
            appraisal = dict(relationship_relevance=p.relevance, goal_congruence=p.valence,
                             certainty=p.certainty, perceived_responsibility=p.agency,
                             coping_potential=p.coping, intensity=p.intensity,
                             perceived_threat=p.threat, evaluated=True, feeling=p.feeling, beside=p.beside)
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
            if commitment and m.value in ("book_01", "book_02") and m.key in (
                "point_at", "inspect", "show", "look_at",
            ):
                events.append(appraise(m, "fulfillment", commitment))
                commitment = None
            else:
                events.append(appraise(m, "shared"))
        elif m.kind in ("relationship", "hypothesis") and m.value in LABELS:
            if m.value == "promise":
                commitment = m.id
            if m.value == "fulfillment":
                if commitment:
                    events.append(appraise(m, m.value, commitment))
                    commitment = None
                continue
            if m.value in ("breach", "betrayal"):
                commitment = None
            events.append(appraise(m, m.value))
    return events


class Psychology:
    def __init__(self, store: MemoryStore, config: PsychologyConfig = DEFAULT):
        self.store = store
        self.config = config
        self.updater = StateUpdater(config)
        # A single immutable checkpoint, with no text or model reasoning. An edited
        # event or a rolled-back preview invalidates the prefix on the next read.
        self._checkpoint = None

    def events(self, db: Connection, profile_id: str) -> list[Appraisal]:
        """Return the validated, replayable evidence sequence in insertion order."""
        return _timeline(self.store.list(db, profile_id))

    def state(self, db: Connection, profile_id: str) -> PsychologicalState:
        """Fold from original evidence to avoid stale snapshots after a correction."""
        events = self.events(db, profile_id)
        now = self.store.now()
        if not events:
            self._checkpoint = None
            return self.updater.initial(now)
        prefix = tuple(e.model_dump_json() for e in events)
        cached = self._checkpoint
        if cached and cached[0] == profile_id and prefix[:len(cached[1])] == cached[1]:
            start = len(cached[1])
            state = cached[2]
        else:
            start = 0
            state = self.updater.initial(events[0].timestamp)
        seen = dict.fromkeys(state.source_event_ids)
        state = state.model_copy(update={"source_event_ids": []})
        for event in events[start:]:
            if event.event_id in seen:
                continue
            seen[event.event_id] = None
            state = self.updater.apply(state, event).model_copy(update={"source_event_ids": []})
        state = state.model_copy(update={"source_event_ids": list(seen)})
        # Cache before clock decay so repeated reads never compound recovery.
        self._checkpoint = (profile_id, prefix, state)
        return self.updater.decay(state, now)

    def express(self, state: PsychologicalState) -> Expression:
        """Project a snapshot to a presentation request without changing it."""
        return self.updater.policy.choose(state)

    def react(self, db: Connection, profile_id: str, session_id: str, turn_id: str,
              text: str, mode: Mode = "FullSystem", *, story_event=None, topic="", parent=None,
              interpret_text=True, contested=False) -> PsychologicalState:
        """Admit at most one claim. In ablations, read no history and persist no state."""
        if mode not in ("NoMemory", "NaiveMemory", "StructuredMemory", "FullSystem"):
            raise ValueError("unknown_memory_mode")
        persist = mode == "FullSystem"
        now = self.store.now()
        ref = json.dumps([session_id, turn_id])
        if persist and _receipt(db, profile_id, "psych", ref):
            return self.state(db, profile_id)
        kind = story_event or (classify(text) if interpret_text else None)
        if kind is None:
            return self.state(db, profile_id) if persist else self.updater.initial(now)
        if persist:
            records = self.store.list(db, profile_id)
            if kind == "denial" and not contested:
                issue = next((m for m in records if m.value in ("betrayal", "attraction", "denial")), None)
                if not issue or issue.value == "denial":
                    return self.state(db, profile_id)
                self.store.delete(db, profile_id, issue.id)
            if kind == "apology":
                last = next((m for m in records if m.value in ("breach", "betrayal", "mistake",
                             "apology", "clarification", "denial")), None)
                if not last or last.value not in ("breach", "betrayal", "mistake"):
                    return self.state(db, profile_id)
                parent = last.id
            if kind == "clarification" and not contested:
                # Only retract the nearest open issue. A denial never erases world evidence.
                issue = next((m for m in records if m.kind in ("relationship", "hypothesis")
                              and m.value in ("uncertainty", "breach", "clarification")), None)
                if not issue or issue.value == "clarification":
                    return self.state(db, profile_id)
                self.store.delete(db, profile_id, issue.id)
            if kind == "fulfillment":
                last = next((e.kind for e in reversed(_timeline(records))
                             if e.kind in ("promise", "fulfillment", "breach", "betrayal")), None)
                if last != "promise":
                    return self.state(db, profile_id)
        hypothesis = kind in ("uncertainty", "attraction")
        lifetime = self.config.time_seconds.hypothesis_lifetime
        m = MemoryRecord(
            id=_id(), profile_id=profile_id, session_id=session_id, turn_id=turn_id,
            kind="hypothesis" if hypothesis else "relationship",
            key=topic or ("commitment" if kind in ("promise", "fulfillment", "breach") else "context"),
            related_event_ids=[parent] if parent else [],
            value=kind, content=LABELS[kind], created_at=now, updated_at=now, valid_from=now,
            expires_at=now + timedelta(seconds=lifetime) if hypothesis else None,
            status="unconfirmed" if hypothesis else "active", confidence=0.2 if hypothesis else 1,
            importance=0.7, source_ref=turn_id,
            source_kind="hypothesis" if hypothesis else "date" if kind == "overnight" else "attributed_user_statement",
        )
        if persist:
            _write(db, m, "ADD", session_id, turn_id)
            _remember(db, profile_id, "psych", ref, m.id)
            return self.state(db, profile_id)
        state = self.updater.initial(now)
        for event in _timeline([m]):
            state = self.updater.apply(state, event)
        return state
