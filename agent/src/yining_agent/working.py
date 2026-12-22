"""Bounded speech history, curated active intentions and provenance-aware retrieval."""
from collections import OrderedDict, deque
from threading import RLock
from time import monotonic

from . import semantic
from .story import ACTIVE
from .memory.models import Perspective, MemoryRecord
from .memory.store import _id, _write


class WorkingSet:
    """Only the client can promote a proposed reply to delivered dialogue."""

    def __init__(self):
        self.lock = RLock()
        self.profiles = OrderedDict()

    def forget(self, profile):
        with self.lock:
            self.profiles.pop(profile, None)

    def _entries(self, req):
        key = (req.session_id, req.date_number, ACTIVE.get()[0].revision)
        entry = self.profiles.get(req.profile_id)
        if entry and entry[0] == key and monotonic() - entry[1] < 1800:
            return entry[2]
        self.forget(req.profile_id)
        return deque(maxlen=48)

    def add(self, req, plan, decision):
        with self.lock:
            if decision.replaces:
                self.forget(req.profile_id)
            text = req.input.text if req.input.source in ("text", "asr") else ""
            if semantic.PRIVATE.search(text) or semantic.INSTRUCTION.search(text):
                return
            rows = self._entries(req)
            rows.append(dict(id=req.turn_id, player=text[:360], proposed=plan.speech_before,
                             said="", pending=bool(plan.speech_before), cut=False,
                             thought=decision.mind, source=req.input.source))
            key = (req.session_id, req.date_number, ACTIVE.get()[0].revision)
            self.profiles[req.profile_id] = (key, monotonic(), rows)
            self.profiles.move_to_end(req.profile_id)
            if len(self.profiles) > 32:
                self.profiles.popitem(last=False)

    def extend(self, req, tail):
        """A late extension cannot follow a cut, profile reset or newer turn."""
        with self.lock:
            entry = self.profiles.get(req.profile_id)
            if not entry or entry[0][:2] != (req.session_id, req.date_number) or not entry[2]:
                return False
            row = entry[2][-1]
            if row["id"] != req.turn_id or not row["pending"]:
                return False
            row["proposed"] += tail
            return True

    def present(self, receipt):
        with self.lock:
            entry = self.profiles.get(receipt.profile_id)
            if not entry or entry[0][0] != receipt.session_id:
                return False
            for row in reversed(entry[2]):
                if row["id"] == receipt.turn_id and row["pending"]:
                    size = len(row["proposed"])
                    n = receipt.characters
                    if n > size or receipt.complete and n != size:
                        return False
                    row.update(pending=False, said=row["proposed"][:n], cut=not receipt.complete)
                    return True
            return False

    def view(self, req):
        with self.lock:
            rows = list(self._entries(req))
            turns, highlights = [], []
            # Bound by characters (conservatively estimated at up to four bytes each).
            budget = 2700
            for row in reversed(rows):
                if not row["player"] and not row["said"]:
                    continue
                item = dict(player=row["player"], yining=row["said"], cut=row["cut"])
                size = len(row["player"]) + len(row["said"]) + 32
                if len(turns) < 12 and size <= budget:
                    turns.append(item)
                    budget -= size
                elif len(highlights) < 6 and row["player"]:
                    # Extractive summary, not an assistant-generated assertion.
                    highlights.append(row["player"][:86])
            active = next((r["thought"] for r in reversed(rows) if r["thought"]), None)
            return dict(recent=turns[::-1], earlier=highlights[::-1]), active


def reflection(db, store, req, decision, consent):
    """An estimate never enters the fact index. Parent deletion invalidates it."""
    mind = decision.mind
    if not mind:
        return
    if not consent:
        mind = mind.model_copy(update=dict(belief="", goal="", open_question="", excerpt=""))
    if not mind.feeling and not decision.event and not mind.intensity and mind.page_choice == "none" and not mind.goal and not mind.belief:
        return
    now = store.now()
    parents = [m for m in store.list(db, req.profile_id) if m.turn_id == req.turn_id]
    if not any(m.kind == "relationship" and m.value == decision.event for m in parents):
        mind = mind.model_copy(update=dict(excerpt=""))
    sources = [m.id for m in parents]
    # Deletion must invalidate both cited facts and the current source.
    sources.extend(decision.links)
    m = MemoryRecord(id=_id(), profile_id=req.profile_id, session_id=req.session_id,
                     turn_id=req.turn_id, kind="reflection", key="appraisal", value="impression",
                     perspective=mind, source_kind="model_estimate", source_ref=req.turn_id,
                     content="以寧的感受與未決想法" + (" · 漫畫修改" if mind.page_choice != "none" else ""),
                     created_at=now, updated_at=now, valid_from=now, importance=mind.intensity,
                     confidence=mind.certainty, related_event_ids=list(dict.fromkeys(sources)))
    _write(db, m, "ADD", req.session_id, req.turn_id)


def intentions(records, current: Perspective | None, notes):
    """Restore authored goals even without permission to store conversational notes."""
    book = ACTIVE.get()[0]
    past = [m.perspective for m in records if notes and m.perspective][:8]
    if current:
        past.insert(0, current)
    latest = next((p for p in past if p.goal or p.belief or p.open_question), None)
    return dict(authored=book.finals.get("goals", "")[:250],
                current=latest.model_dump(include={"goal", "belief", "certainty", "open_question"})
                if latest else {}, recent_dates=list(dict.fromkeys(
                    p.date for p in past if p.date))[:3])
