"""A transaction-scoped repository of attributed evidence and verified observations."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from sqlite3 import Connection
from uuid import uuid4

from . import journal
from .db import Database, Transaction, ensure_session
from .anchors import folded
from .facts import identity, preference_slot
from .models import (
    POLICY, Binding, Clock, EmbeddingProvider, MemoryPolicy, MemoryRecord, Mode, ObservedEvent, Statement,
)
from .retrieval import Candidate, rank
from .statements import canonical_value, normalize, parse_statement
from .subjects import property_key


def _id() -> str:
    return "mem_" + uuid4().hex


def _write(db: Connection, m: MemoryRecord, operation: str, session: str, turn: str) -> None:
    ensure_session(db, m.profile_id, m.session_id)
    db.execute(
        """INSERT INTO mem_records(id,profile_id,session_id,payload) VALUES (?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET payload=excluded.payload
           WHERE mem_records.profile_id=excluded.profile_id""",
        (m.id, m.profile_id, m.session_id, m.model_dump_json()),
    )
    db.execute("INSERT INTO mem_revisions VALUES (?,?,?,?,?)",
               (m.id, operation, m.updated_at.isoformat(), session, turn))


def _receipt(db: Connection, profile: str, category: str, ref: str) -> str | None:
    row = db.execute(
        "SELECT outcome FROM mem_seen WHERE profile_id=? AND category=? AND ref=?",
        (profile, category, ref),
    ).fetchone()
    return row[0] if row else None


def _remember(db: Connection, profile: str, category: str, ref: str, outcome: str) -> None:
    db.execute("INSERT INTO mem_seen VALUES (?,?,?,?)", (profile, category, ref, outcome))


def _describe(key: str, value: str, temporary: bool) -> str:
    noun = {"drink": "飲品", "music": "音樂", "book": "書籍"}[key]
    when = "暫時選擇" if temporary else "偏好"
    return f"玩家自述{noun}{when}「{value}」"


def _independent_quotes(rows, retired):
    """Keep only consented verbatim evidence of unrelated relationship events.

    An explicit deletion always purges free text. On a version change the
    numeric state must not outlive the source of an independent event.
    """
    if not retired or not retired.binding:
        return set()
    blocked = {folded(normalize(retired.entry.value))}
    if retired.kind == "preference":
        blocked.update(folded(normalize(alias)) for alias, value in POLICY.aliases.items()
                       if value == retired.entry.value)
    witnesses = {(m.session_id, m.turn_id): m.id for m in rows
                 if m.kind == "relationship" and m.status == "active"
                 and m.source_kind == "attributed_user_statement"}
    witnesses.pop((retired.session_id, retired.turn_id), None)
    keep = set()
    for m in rows:
        witness = witnesses.get((m.session_id, m.turn_id))
        if not witness or retired.id in m.related_event_ids:
            continue
        if m.id == witness and m.event_quote:
            excerpt = m.event_quote
        elif witness in m.related_event_ids and m.perspective and m.perspective.excerpt:
            excerpt = m.perspective.excerpt
        else:
            continue
        text = folded(normalize(excerpt))
        if not any(value in text for value in blocked):
            keep.add(m.id)
    return keep


class MemoryStore(Database):
    """Use 'with store.transaction() as db' and pass db to each method in a turn."""

    def __init__(self, path: str | Path, clock: Clock | None = None, *,
                 policy: MemoryPolicy = POLICY, embedding: EmbeddingProvider | None = None):
        self.policy = policy
        self.embedding = embedding
        super().__init__(path, clock)

    @staticmethod
    def _all(db: Connection, profile_id: str) -> list[MemoryRecord]:
        rows = db.execute(
            "SELECT payload FROM mem_records WHERE profile_id=? ORDER BY rowid DESC",
            (profile_id,),
        )
        if isinstance(db, Transaction):
            return list(db.records(rows, MemoryRecord.model_validate_json))
        return [MemoryRecord.model_validate_json(row[0]) for row in rows]

    def list(self, db: Connection, profile_id: str, history: bool = False) -> list[MemoryRecord]:
        """List records newest first. History includes invalid items for the editor only."""
        self.expire(db, profile_id)
        if history:
            return self._all(db, profile_id)
        return self._select(db, profile_id, "json_extract(payload,'$.status') IN ('active','unconfirmed')")

    @staticmethod
    def _select(db, profile, condition, args=()):
        rows = db.execute("SELECT payload FROM mem_records WHERE profile_id=? AND " + condition
                          + " ORDER BY rowid DESC", (profile, *args))
        if isinstance(db, Transaction):
            return list(db.records(rows, MemoryRecord.model_validate_json))
        return [MemoryRecord.model_validate_json(row[0]) for row in rows]

    @classmethod
    def turn_records(cls, db, profile, session, turn):
        return cls._select(db, profile, """session_id=? AND json_extract(payload,'$.turn_id')=?
                            AND json_extract(payload,'$.status') IN ('active','unconfirmed')""", (session, turn))

    def by_id(self, db, profile, keys):
        ids = list(dict.fromkeys(keys))
        if not ids:
            return []
        return self._select(db, profile, "id IN (" + ",".join("?" for _ in ids) + ")", ids)

    def context(self, db, profile, *, expire=True):
        """Exclude revoked records before deserialization, including in historical queries."""
        if expire:
            self.expire(db, profile)
        condition = """
            json_extract(payload,'$.status') IN ('active','unconfirmed','superseded') AND (
              json_extract(payload,'$.kind') != 'reflection'
              OR json_extract(payload,'$.perspective.progress') != 'none'
              OR json_extract(payload,'$.perspective.page_choice') != 'none'
              OR rowid IN (SELECT rowid FROM mem_records WHERE profile_id=?
                           AND json_extract(payload,'$.kind')='reflection' ORDER BY rowid DESC LIMIT 12)
              OR EXISTS (SELECT 1 FROM mem_records AS event
                         WHERE event.profile_id=mem_records.profile_id AND event.session_id=mem_records.session_id
                           AND json_extract(event.payload,'$.turn_id')=json_extract(mem_records.payload,'$.turn_id')
                           AND json_extract(event.payload,'$.kind') IN ('relationship','hypothesis'))
            )"""
        return self._select(db, profile, condition, (profile,))

    def properties(self, db, profile, *, expire=True):
        if expire:
            self.expire(db, profile)
        return self._select(db, profile, "json_extract(payload,'$.kind') IN ('note','preference')")

    @staticmethod
    def last_expiry(db: Connection, profile: str):
        """A journal read can expire a choice before the next turn starts."""
        return db.execute("""SELECT MAX(json_extract(payload,'$.updated_at')) FROM mem_records
                             WHERE profile_id=? AND json_extract(payload,'$.status')='expired'
                             AND json_extract(payload,'$.kind') IN ('note','preference')""",
                          (profile,)).fetchone()[0]

    def expire(self, db: Connection, profile_id: str, *, now: datetime | None = None) -> int:
        condition = ("json_extract(payload,'$.expires_at') IS NOT NULL "
                     "AND json_extract(payload,'$.status') IN ('active','unconfirmed')")
        return self._expire(db, self._select(db, profile_id, condition), now=now)

    def _expire(self, db, records, *, now=None):
        now = now or self.now()
        count = 0
        for m in records:
            if m.status in ("active", "unconfirmed") and m.expires_at and m.expires_at <= now:
                self._retire(db, m, "expired", "expiry", "clock", now)
                count += 1
        return count

    @staticmethod
    def _forget_estimates(db: Connection, profile_id: str, *, retired: MemoryRecord | None = None) -> None:
        # A later thought may paraphrase a record even without a direct citation.
        # Remove free text conservatively. Preserve numeric replay and chosen page.
        rows = MemoryStore._all(db, profile_id)
        keep = _independent_quotes(rows, retired)
        for item in rows:
            p = item.perspective
            if item.kind == "note" and item.binding and item.value != item.binding.literal:
                # Scrub older saves that copied the entire utterance into each sibling.
                revised = item.model_copy(update={"value": item.binding.literal})
            elif item.event_quote and item.id not in keep:
                revised = item.model_copy(update={"event_quote": ""})
            elif p and (p.goal or p.belief or p.open_question or p.excerpt or p.initiative or p.opportunity):
                clean = p.model_copy(update=dict(goal="", belief="", open_question="",
                                                 excerpt=p.excerpt if item.id in keep else "",
                                                 initiative="", opportunity="", task_ref="",
                                                 plan_execution="", progress="none"))
                if clean == p:
                    continue
                revised = item.model_copy(update={"perspective": clean})
            else:
                continue
            db.execute("UPDATE mem_records SET payload=? WHERE id=? AND profile_id=?",
                       (revised.model_dump_json(), item.id, profile_id))

    @staticmethod
    def _retire(db: Connection, m: MemoryRecord, status: str, session: str, turn: str,
                now: datetime) -> None:
        operation = {"superseded": "UPDATE", "corrected": "CORRECT", "expired": "EXPIRE"}[status]
        updated = m.model_copy(update={"updated_at": now, "status": status})
        _write(db, updated, operation, session, turn)
        if m.kind in ("preference", "note"):
            MemoryStore._forget_estimates(db, m.profile_id, retired=m)

    def _preference(self, db: Connection, profile: str, session: str, turn: str,
                    key: str, value: str, temporary: bool, operation: str,
                    supersedes: str | None = None, day: int = 0, *, deadline=None) -> MemoryRecord:
        now = self.now()
        expires = deadline or (now + timedelta(seconds=self.policy.temporary_seconds) if temporary else None)
        rows = self.list(db, profile, history=True)
        owner = next((x.binding.entity for x in rows if x.binding and identity(x.binding.subject) == "我"), "player")
        binding = Binding(entity=owner, slot=key, subject="我", attribute=key, literal=value)
        m = MemoryRecord(
            binding=binding, day=day, id=_id(), profile_id=profile, kind="preference", key=key, value=value,
            content=_describe(key, value, temporary), source_kind="attributed_user_statement",
            source_ref=turn, session_id=session, turn_id=turn, created_at=now, updated_at=now,
            valid_from=now, expires_at=expires, confidence=1, importance=0.8,
            supersedes_id=supersedes,
        )
        _write(db, m, operation, session, turn)
        return m

    def learn(self, db: Connection, profile_id: str, session_id: str, turn_id: str,
              text: str, *, statement: Statement | None = None, additional=False) -> str:
        """Resolve a validated semantic candidate or use the offline parser."""
        # Keep old receipts readable. Extra categories in an atomic turn
        # have distinct receipts but share the original source turn ID.
        ref = json.dumps([session_id, turn_id, statement.key] if additional else [session_id, turn_id])
        seen = _receipt(db, profile_id, "learn", ref)
        if seen:
            return seen
        s = statement if statement is not None else parse_statement(text, self.policy)
        op = s.operation
        if op == "NO_OP":
            return op
        ensure_session(db, profile_id, session_id)
        rows = [m for m in self.properties(db, profile_id) if s.key and preference_slot(m) == s.key]
        active = [m for m in rows if m.status == "active" and bool(m.expires_at) == s.temporary]
        # Classic statements have neither note consent nor a reviewed predecessor.
        # A correction or deletion addresses the entire history of this slot.
        affected = rows if op in ("DELETE", "CORRECT") else active
        if any(m.kind == "note" for m in affected):
            op = "CLARIFY"
        same = next((m for m in active if m.value == s.value), None)
        replaces = []
        if op == "DELETE":
            for m in rows:
                self.delete(db, profile_id, m.id)
        elif op == "CORRECT":
            replaces = [m for m in rows if m.status != "corrected"]
        elif op == "CLARIFY":
            pass
        elif same and not s.temporary and (op != "UPDATE" or len(active) == 1):
            op = "NO_OP"
        elif op == "ADD" and active and not s.temporary:
            op = "CLARIFY"
        elif op == "MERGE" and any(m.value == "不喝茶" and "茶" in s.value for m in active):
            op = "CLARIFY"
        elif op == "UPDATE" or s.temporary:
            replaces = active
            op = "UPDATE" if active else "ADD"
        elif not active:
            op = "ADD"
        if op in ("ADD", "MERGE", "UPDATE", "CORRECT"):
            now = self.now()
            for m in replaces:
                status = "corrected" if op == "CORRECT" else "superseded"
                self._retire(db, m, status, session_id, turn_id, now)
            self._preference(db, profile_id, session_id, turn_id, s.key, s.value,
                             s.temporary, op, replaces[0].id if replaces else None)
        _remember(db, profile_id, "learn", ref, op)
        return op

    def remember_note(self, db, profile, session, turn, key, quote, op, *, report=None):
        """Store only a bounded, exact player excerpt. No assistant-written biography."""
        if report and (not key.startswith("report_") or report.owner not in quote):
            raise ValueError("unattributed_note")
        key = property_key(key)
        if key in self.policy.values:
            # Reserved for reviewed preferences, never for free-text note updates.
            return "CLARIFY"
        notes = [m for m in self.list(db, profile) if m.kind == "note"]
        active = [m for m in notes if property_key(m.key) == key]
        if op in ("CORRECT", "UPDATE") and not active and not report and key.startswith("topic_"):
            # A changed model label may still contain the original literal object.
            # Only accept a unique, exact mention present in both source utterances.
            linked = [m for m in notes if m.key.startswith("topic_") and len(m.key[6:]) >= 2
                      and m.key[6:] in quote and m.key[6:] in m.value]
            if not linked and len(key[6:]) >= 3 and key[6:] in quote:
                # A shortened noun must occur literally at both ends, e.g.
                # the same object without its adjective. No fuzzy person merge.
                linked = [m for m in notes if m.key.startswith("topic_")
                          and m.key.endswith(key[6:]) and key[6:] in m.value]
            if len(linked) == 1:
                active, key = linked, property_key(linked[0].key)
            elif linked or notes:
                return "CLARIFY"
        if active and report and any(not m.report for m in active):
            return "CLARIFY"
        if any(m.value == quote for m in active):
            return "NO_OP"
        now = self.now()
        if report and report.preference and active and op == "ADD":
            return "NO_OP" if any(m.report == report for m in active) else "CLARIFY"
        if op in ("CORRECT", "UPDATE"):
            if len(active) > 1:
                return "CLARIFY"
            for item in active:
                self._retire(db, item, "corrected" if op == "CORRECT" else "superseded",
                             session, turn, now)
        reported = key.startswith("report_")
        attribution = "玩家轉述" if reported else "玩家自述"
        record = MemoryRecord(id=_id(), profile_id=profile, session_id=session, turn_id=turn,
                              kind="note", report=report, key=key, value=quote, content=f"{attribution}「{quote}」",
                              source_kind="reported_statement" if reported else "attributed_user_statement",
                              source_ref=turn,
                              supersedes_id=active[0].id if active and op in ("UPDATE", "CORRECT") else None,
                              created_at=now, updated_at=now, valid_from=now, confidence=.9, importance=.75)
        _write(db, record, op, session, turn)
        return op

    def correct(self, db: Connection, profile_id: str, memory_id: str, value: str,
                session_id: str = "editor", turn_id: str | None = None) -> MemoryRecord:
        """Replace an active preference with a validated value. Raise on stale/wrong IDs."""
        turn_id = turn_id or uuid4().hex
        key, canonical = canonical_value(value, self.policy)
        rows = self.list(db, profile_id)
        old = next((m for m in rows if m.id == memory_id and m.kind == "preference"), None)
        if not old or old.key != key or any(
            m.kind == "note" and preference_slot(m) == key and bool(m.expires_at) == bool(old.expires_at)
            for m in rows
        ):
            raise ValueError("invalid_memory_or_type")
        journal.purge(db, profile_id)
        self._retire(db, old, "corrected", session_id, turn_id, self.now())
        for m in rows:
            if m.kind == "preference" and m.id != old.id and m.key == key and m.value == canonical:
                if bool(m.expires_at) == bool(old.expires_at):
                    return m
        return self._preference(db, profile_id, session_id, turn_id, key, canonical,
                                bool(old.expires_at), "CORRECT", old.id, old.day, deadline=old.expires_at)

    def record_topic(self, db, req, topic):
        """A mention cannot satisfy a commitment, issue a receipt or certify a story as heard."""
        key, target, content = topic
        # A confirmed question and a simultaneous gesture are distinct facts.
        ref = json.dumps([req.session_id, req.turn_id, key])
        if _receipt(db, req.profile_id, "topic", ref):
            return
        now = self.now()
        record = MemoryRecord(
            id=_id(), profile_id=req.profile_id, session_id=req.session_id, turn_id=req.turn_id,
            kind="episode", key=key, value=target, day=req.date_number, object_ids=[target],
            content=content, source_kind="room_topic", source_ref=req.turn_id,
            created_at=now, updated_at=now, valid_from=now, confidence=1., importance=.7,
        )
        _write(db, record, "ADD", req.session_id, req.turn_id)
        _remember(db, req.profile_id, "topic", ref, record.id)

    def observe(self, db: Connection, profile_id: str, session_id: str, turn_id: str, *,
                event_id: str, action_id: str, actor: str, target_id: str, action: str,
                participants: list[str], world_revision: int, content: str,
                source_kind: str = "unity", day: int = 0) -> MemoryRecord | None:
        """Called only by the success handler after validating receipt against the plan."""
        if actor != "yining" or not {"yining", "player"} <= set(participants):
            return None
        if _receipt(db, profile_id, "event", event_id) or _receipt(db, profile_id, "action", action_id):
            return None
        now = self.now()
        event = ObservedEvent(
            event_id=event_id, action_id=action_id, actor=actor, action=action,
            target_id=target_id, participants=participants, world_revision=world_revision,
            timestamp=now, source_kind=source_kind,
        )
        m = MemoryRecord(
            id=_id(), profile_id=profile_id, day=day, kind="episode", key=action, value=target_id,
            content=content, source_kind=source_kind, source_ref=event_id,
            session_id=session_id, turn_id=turn_id, created_at=now, updated_at=now,
            valid_from=now, confidence=1, importance=0.9, related_event_ids=[event_id],
            object_ids=[target_id], observation=event,
        )
        _write(db, m, "ADD", session_id, turn_id)
        _remember(db, profile_id, "event", event_id, m.id)
        _remember(db, profile_id, "action", action_id, m.id)
        return m

    def explain(self, db: Connection, profile_id: str, text: str,
                mode: Mode = "FullSystem") -> list[Candidate]:
        """In-memory diagnostics for development. Never persist or expose rejected text."""
        if mode == "NoMemory":
            return []
        return rank(self.list(db, profile_id, history=True), text, self.now(), mode,
                    self.policy, self.embedding)

    def retrieve(self, db: Connection, profile_id: str, text: str,
                 mode: Mode = "FullSystem") -> list[MemoryRecord]:
        """Return ranked, in-budget evidence for one profile without writing a cache."""
        return [c.memory for c in self.explain(db, profile_id, text, mode) if c.selected]

    def delete(self, db: Connection, profile_id: str, memory_id: str) -> bool:
        """Purge record and revisions. Receipts contain only opaque IDs and operations."""
        targets = self.by_id(db, profile_id, [memory_id])
        if not targets:
            return False
        target, = targets
        removed = {memory_id}
        if target.kind == "hypothesis":
            # This turn's words and the estimate are separate records, but
            # an explicit request to forget either must remove both.
            removed.update(m.id for m in self.by_id(db, profile_id, target.related_event_ids)
                           if m.is_statement and (m.session_id, m.turn_id) == (target.session_id, target.turn_id))
        journal.purge(db, profile_id)
        for item in reversed(self._all(db, profile_id)):
            if (item.kind in ("relationship", "hypothesis", "reflection")
                    and removed.intersection(item.related_event_ids)):
                removed.add(item.id)
        db.executemany("DELETE FROM mem_records WHERE profile_id=? AND id=?",
                       [(profile_id, key) for key in removed])
        self._forget_estimates(db, profile_id)
        return True

    def clear(self, db: Connection, profile_id: str) -> None:
        """Forget records, retaining content-free replay guards for late requests."""
        journal.purge(db, profile_id)
        db.execute("DELETE FROM mem_records WHERE profile_id=?", (profile_id,))

    def reset(self, db: Connection, profile_id: str) -> None:
        """Remove the entire memory namespace of this save, including replay guards."""
        db.execute("DELETE FROM mem_profiles WHERE profile_id=?", (profile_id,))
