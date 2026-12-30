"""Bounded speech history, curated active intentions and provenance-aware retrieval."""
from collections import OrderedDict, deque
from datetime import datetime
from hashlib import blake2s
import json
from threading import RLock
from time import monotonic

from . import agenda, semantic
from .story import ACTIVE, norm
from .memory.models import Perspective, MemoryRecord
from .memory.store import MemoryStore, _id, _write


def _compact(text):
    return "".join(c for c in norm(text) if c.isalnum())


def _cue(text):
    # Local equality lookup only. Never send this index to a provider.
    return blake2s(_compact(text[:360]).encode(), digest_size=16).hexdigest()


def _observed(req):
    senses = getattr(getattr(req, "world", None), "senses", None)
    if not senses:
        return {}
    return {name: getattr(senses, name) for name in ("seat", "focus", "held", "partner_held", "page")}


def initiative_feedback(rows, req):
    """Distinguish an unanswered approach from an interruption or a new observation.

    Only the dialogue window contains words, and only confirmed receipts prove
    delivery. A scheduled movement below is a decision, not a completed act.
    """
    current = _observed(req)
    prior = rows[-1]["observed"] if rows else {}
    changed = [k for k in current if k in prior and current[k] != prior[k]]
    choices, feedback, later = [], {}, []
    for row in reversed(rows):
        if row["source"] != "ambient" or row["handoff"]:
            channel = "handoff" if row["handoff"] else row["source"]
            if channel not in later:
                later.append(channel)
            continue
        if len(choices) < 3:
            choices.append(row["choice"])
        if not feedback and row["proposed"]:
            status = "pending" if row["pending"] else "interrupted" if row["cut"] else "delivered"
            feedback = dict(move=row["choice"]["move"], delivery=status, later_inputs=later[::-1])
        if feedback and len(choices) == 3:
            break
    return dict(recent_choices=choices[::-1], last_spoken=feedback, changed=changed)


class _Window(dict):
    """Join keys must not be serialized by clients that unpack the entire window."""
    __slots__ = ("session_contact",)


def _session_contact(rows, req):
    """Local join keys only. The prompt is built from live evidence in agenda."""
    later = None
    for row in reversed(rows):
        if row["source"] != "ambient" or row["handoff"]:
            later = row
            continue
        if not row["proposed"] and not row.get("outcomes"):
            continue
        if semantic.PRIVATE.search(row["said"]) or semantic.INSTRUCTION.search(row["said"]):
            return {}
        delivery = "pending" if row["pending"] else "interrupted" if row["cut"] else "delivered"
        return dict(day=req.date_number, move=row["choice"]["move"],
                    delivery=delivery if row["proposed"] else "silent", said=row["said"],
                    references=row["references"], outcomes=list(row.get("outcomes", ())),
                    later_input=("handoff" if later["handoff"] else later["source"]) if later else "none",
                    later_turn=(req.session_id, later["id"]) if later else None)
    return {}


def prior_initiative(db, req, book, since=None):
    """Use the bounded presentation index, never an unplayed or erased turn.

    Only a complete client receipt enters this index, and only with consent.
    Player responses are represented by channel and live record references;
    no stored transcript or unreviewed phrase can become player testimony.
    """
    cutoff = datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp() if since else 0
    row = db.execute("""
        SELECT t.rowid,t.turn,t.date_number,t.plan FROM delivered d JOIN turns t
          ON t.profile=d.profile AND t.turn=d.turn
        WHERE d.profile=? AND d.revision=? AND t.status IN ('done','closed') AND t.started>?
          AND t.date_number>0 AND t.date_number<? AND t.plan IS NOT NULL
          AND json_extract(t.trace,'$.policy')='initiative'
          AND json_extract(t.trace,'$.phase')='done'
        ORDER BY d.rowid DESC LIMIT 1""",
        (req.profile_id, ACTIVE.get()[0].revision, cutoff, book.day)).fetchone()
    if row is None:
        return {}
    order, turn, day, raw = row
    plan = json.loads(raw)
    speech = plan.get("speech_before", "")
    if not speech or semantic.PRIVATE.search(speech) or semantic.INSTRUCTION.search(speech):
        return {}
    # This is a subsequent input, not proof of engagement or consent. Do
    # not treat a later day or passive polling as an answer to an offer.
    later = db.execute("""
        SELECT session,turn,json_extract(trace,'$.source'),json_extract(trace,'$.policy')
        FROM turns WHERE profile=? AND rowid>? AND date_number=? AND status IN ('done','closed')
          AND json_extract(trace,'$.phase')='done'
          AND (json_extract(trace,'$.source') IN ('asr','text','point','gaze')
               OR json_extract(trace,'$.policy')='handoff')
        ORDER BY rowid LIMIT 1""", (req.profile_id, order, day)).fetchone()
    outcomes = []
    if plan.get("actions"):
        states = dict(db.execute("SELECT action,state FROM steps WHERE profile=? AND turn=?",
                                 (req.profile_id, turn)))
        outcomes = [dict(action=a["type"], target=a["target_id"], status=states[a["action_id"]])
                    for a in plan["actions"] if a["action_id"] in states]
    return dict(day=day, move=plan["initiative"], delivery="delivered", said=speech,
                references=plan.get("memory_refs", []), outcomes=outcomes,
                later_input=("handoff" if later[3] == "handoff" else later[2]) if later else "none",
                later_turn=(later[0], later[1]) if later else None)


def index_delivery(db, receipt, revision, player):
    """Index the existing plan only. No additional copy of the dialogue."""
    profile = receipt.profile_id
    # Playback may finish before the action. Preserve the presentation receipt
    # independently; neither the goal nor the scene outcome is confirmed here.
    db.execute("""INSERT OR IGNORE INTO delivered
                  SELECT profile,turn,?,? FROM turns
                  WHERE profile=? AND session=? AND turn=? AND status IN ('acting','done','closed')
                    AND plan IS NOT NULL""",
               (revision, _cue(player), profile, receipt.session_id, receipt.turn_id))
    db.execute("""DELETE FROM delivered WHERE profile=? AND rowid NOT IN
                  (SELECT rowid FROM delivered WHERE profile=? ORDER BY rowid DESC LIMIT 96)""",
               (profile, profile))


def phrasing(db, req, since=None):
    """Only reuse uncited speech as negative examples for the same prompt.
    Unrelated replies stay local, for duplicate detection, never for grounding.
    """
    cue = _cue(req.input.text)
    previous, same = [], []
    cutoff = datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp() if since else 0
    for key, raw in db.execute("""SELECT d.cue,t.plan FROM delivered d JOIN turns t
             ON t.profile=d.profile AND t.turn=d.turn
             WHERE d.profile=? AND d.revision=? AND t.status='done' AND t.plan IS NOT NULL
             AND t.started>=? ORDER BY d.rowid DESC LIMIT 96""", (req.profile_id, ACTIVE.get()[0].revision, cutoff)):
        plan = json.loads(raw)
        line = plan["speech_before"]
        if (plan["memory_refs"] or plan["actions"] or not line or semantic.PRIVATE.search(line)
                or semantic.INSTRUCTION.search(line)):
            continue
        previous.append(_compact(line))
        if key == cue and len(same) < 4:
            same.append(line[:44])
    return previous, same


def repeated(speech, previous):
    """Ignore punctuation, and catch a recycled opening with a new tail."""
    line = _compact(speech)
    if len(line) < 3:
        return False
    for other in previous:
        if line == other or len(line) >= 6 and other.startswith(line):
            return True
        # A change in the first one or two characters can leave the
        # entire substantive clause identical, including on short lines.
        if min(len(line), len(other)) >= 8 and abs(len(line) - len(other)) <= 2:
            width = min(len(line), len(other)) - 2
            if line[-width:] == other[-width:]:
                return True
        if min(len(line), len(other)) >= 9:
            width = min(len(line), len(other), 20)
            left, right = line[:width], other[:width]
            a = {left[i:i+2] for i in range(width - 1)}
            b = {right[i:i+2] for i in range(width - 1)}
            if len(a & b) >= .8 * max(len(a), len(b)):
                return True
    return False


class _Visit(deque):
    """A verified request for space survives sensor traffic, even after row eviction."""
    __slots__ = ("space",)

    def __init__(self):
        super().__init__(maxlen=48)
        self.space = False


class WorkingSet:
    """Only the client can promote a proposed reply to delivered dialogue."""

    def __init__(self):
        self.lock = RLock()
        self.profiles = OrderedDict()
        self.expiry = OrderedDict()

    def forget(self, profile):
        with self.lock:
            self.profiles.pop(profile, None)
            self.expiry.pop(profile, None)

    def _entries(self, req):
        key = (req.session_id, req.date_number, ACTIVE.get()[0].revision)
        entry = self.profiles.get(req.profile_id)
        if entry and entry[0] == key and monotonic() - entry[1] < 1800:
            return entry[2]
        # This session's rows and the database expiry marker have different
        # lifetimes. Dropping both here invalidates every turn after an expiry.
        self.profiles.pop(req.profile_id, None)
        return _Visit()

    def conversation_space(self, req, vote, recent):
        """Bind a verified boundary to this visit until another actual utterance."""
        with self.lock:
            entry = self.profiles.get(req.profile_id)
            if (not entry or entry[0] != (req.session_id, req.date_number, ACTIVE.get()[0].revision)
                    or monotonic() - entry[1] >= 1800):
                return vote
            rows = entry[2]
            if vote == "space":
                cited = next((r["player"] for r in reversed(recent) if r["player"]), "")
                latest = next((r["player"] for r in reversed(rows) if r["player"]), "")
                if cited and cited == latest:
                    rows.space = True
            return "space" if rows.space else vote

    def add(self, req, plan, decision):
        with self.lock:
            if decision.replaces:
                self.profiles.pop(req.profile_id, None)
            text = req.input.text if req.input.source in ("text", "asr") else ""
            if semantic.PRIVATE.search(text) or semantic.INSTRUCTION.search(text):
                return
            rows = self._entries(req)
            if text.strip():
                rows.space = False
            senses = getattr(getattr(req, "world", None), "senses", None)
            choice = dict(move=getattr(plan, "initiative", "speak"), movement=getattr(plan, "movement", "stay"))
            if getattr(plan, "gaze", None):
                choice["gaze"] = plan.gaze.target_id or plan.gaze.kind
            rows.append(dict(id=req.turn_id, player=text[:360], proposed=plan.speech_before,
                             said="", pending=bool(plan.speech_before), cut=False,
                             references=tuple(getattr(plan, "memory_refs", ())),
                             observed=_observed(req), handoff=bool(senses and senses.handed), choice=choice,
                             tone=getattr(getattr(plan, "speech_style", None), "tone", ""),
                             thought=decision.mind, source=req.input.source))
            key = (req.session_id, req.date_number, ACTIVE.get()[0].revision)
            self.profiles[req.profile_id] = (key, monotonic(), rows)
            self.profiles.move_to_end(req.profile_id)
            if len(self.profiles) > 32:
                self.profiles.popitem(last=False)

    def observe_result(self, receipt, action):
        """Keep terminal scene results separate from what either person said."""
        with self.lock:
            entry = self.profiles.get(receipt.profile_id)
            if not entry or entry[0][0] != receipt.session_id:
                return
            for row in reversed(entry[2]):
                if row["id"] == receipt.turn_id:
                    outcome = dict(action=action.type, target=action.target_id, status=receipt.status)
                    if receipt.status == "succeeded":
                        # The coordinator has matched this observation to the action.
                        # Presence never transfers agency to the other participant.
                        event = receipt.observed_events[0]
                        outcome.update(actor=event.actor,
                                       shared={"player", "yining"} <= set(event.participants))
                    row.setdefault("outcomes", []).append(outcome)
                    return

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

    @staticmethod
    def _can_finish_replay(entry, row, receipt, db):
        """A cut may advance once to the exact current, fully delivered reply."""
        if (row is not entry[2][-1] or not row["cut"] or not receipt.complete
                or len(row["said"]) >= len(row["proposed"]) or not row["proposed"].startswith(row["said"])
                or entry[0][2] != ACTIVE.get()[0].revision or monotonic() - entry[1] >= 1800):
            return False
        if db is None:
            return True  # Session-only history, without a delivery index.
        # A newer pending turn or a deleted/replaced plan can exist even if no
        # additional utterance has yet been appended to the conversation.
        latest = db.execute("""SELECT session, turn, date_number, status, json_extract(plan,'$.speech_before')
                               FROM turns WHERE profile=? ORDER BY rowid DESC LIMIT 1""",
                            (receipt.profile_id,)).fetchone()
        return latest is not None and tuple(latest) == (
            receipt.session_id, receipt.turn_id, entry[0][1], "done", row["proposed"])

    def present(self, receipt, db=None):
        with self.lock:
            entry = self.profiles.get(receipt.profile_id)
            if not entry or entry[0][0] != receipt.session_id:
                return False
            for row in reversed(entry[2]):
                if row["id"] == receipt.turn_id:
                    size = len(row["proposed"])
                    n = receipt.characters
                    if n > size or receipt.complete and n != size:
                        return False
                    if not row["pending"] and not self._can_finish_replay(entry, row, receipt, db):
                        return False
                    if db is not None and receipt.complete and n:
                        index_delivery(db, receipt, entry[0][2], row["player"])
                        if row["thought"] and row["thought"].progress == "pursue":
                            # Receipt outlives the bounded anti-repetition index.
                            records = MemoryStore.turn_records(db, receipt.profile_id, receipt.session_id,
                                                               receipt.turn_id)
                            for item in records:
                                if item.perspective and item.perspective.progress == "pursue":
                                    heard = item.perspective.model_copy(update={"delivered": True})
                                    _write(db, item.model_copy(update={"perspective": heard}),
                                           "UPDATE", receipt.session_id, receipt.turn_id)
                                    break
                    row.update(pending=False, said=row["proposed"][:n], cut=not receipt.complete)
                    return True
            return False

    def view(self, req, *, expiry=None):
        with self.lock:
            if expiry and self.expiry.get(req.profile_id) != expiry:
                self.forget(req.profile_id)
                self.expiry[req.profile_id] = expiry
                if len(self.expiry) > 32:
                    self.expiry.popitem(last=False)
            elif expiry:
                self.expiry.move_to_end(req.profile_id)
            visit = self._entries(req)
            rows = list(visit)
            turns, highlights = [], []
            # Bound by characters (conservatively estimated at up to four bytes each).
            budget = 2700
            in_recent = True
            for row in reversed(rows):
                if not row["player"] and not row["said"] and not row.get("outcomes"):
                    # An unsolicited line may be interrupted before a single
                    # character is confirmed. Keep its boundary so an older
                    # exchange cannot become the most recent one by mistake.
                    if turns or not (row["pending"] or row["cut"]):
                        continue
                item = dict(player=row["player"], yining=row["said"], cut=row["cut"])
                if row["pending"]:
                    item["pending"] = True
                size = len(row["player"]) + len(row["said"]) + 32
                if row.get("outcomes"):
                    item["outcomes"] = list(row["outcomes"])
                    size += len(json.dumps(item["outcomes"]))
                if in_recent and len(turns) < 12 and size <= budget:
                    turns.append(item)
                    budget -= size
                    continue
                # Older short turns must not jump forward over a longer turn.
                in_recent = False
                if len(highlights) < 6 and row["player"]:
                    # Extractive summary, not an assistant-generated assertion.
                    highlights.append(row["player"][:86])
            active = next((r["thought"] for r in reversed(rows) if r["thought"]), None)
            tones = [r["tone"] for r in rows if r["said"] and r["tone"] and not r["cut"]]
            window = _Window(recent=turns[::-1], earlier=highlights[::-1], delivery=tones[-3:])
            if req.input.source == "ambient":
                window["feedback"] = initiative_feedback(rows, req)
                if visit.space:
                    window["feedback"]["space_requested"] = True
                window.session_contact = _session_contact(rows, req)
            return window, active


def reflection(db, store, req, decision, consent):
    """An estimate never enters the fact index. Parent deletion invalidates it."""
    mind = decision.mind
    if not mind:
        return
    if (getattr(req.input, "source", None) == "ambient" and req.world.senses
            and not req.world.senses.handed and not mind.beside
            and not mind.intensity and not decision.event and mind.progress == "none"
            and mind.page_choice == "none"):
        # A poll without a change belongs in the session feedback, not in
        # the limited window of persisted appraisals for the next visit.
        return
    if not consent:
        mind = mind.model_copy(update=dict(belief="", goal="", open_question="", excerpt="",
                                           initiative="", opportunity="", task_ref="", plan_execution="", progress="none"))
    if (not mind.feeling and not decision.event and not mind.intensity and mind.page_choice == "none"
            and not mind.goal and not mind.belief and mind.progress == "none"):
        return
    parents = store.turn_records(db, req.profile_id, req.session_id, req.turn_id)
    if any(m.kind == "reflection" for m in parents):
        # A later evidence review may add a missing claim, never a second
        # psychological reaction to an input that has already been appraised.
        return
    now = store.now()
    if not any(m.kind == "relationship" and m.value == decision.event for m in parents):
        mind = mind.model_copy(update=dict(excerpt=""))
    sources = [m.id for m in parents]
    # Deletion must invalidate both cited facts and the current source.
    sources.extend(decision.links)
    if mind.task_ref:
        sources.append(mind.task_ref)
    m = MemoryRecord(id=_id(), profile_id=req.profile_id, session_id=req.session_id,
                     turn_id=req.turn_id, day=req.date_number, kind="reflection", key="appraisal", value="impression",
                     perspective=mind, source_kind="model_estimate", source_ref=req.turn_id,
                     content="以寧的感受與未決想法" + (" · 漫畫修改" if mind.page_choice != "none" else ""),
                     created_at=now, updated_at=now, valid_from=now, importance=mind.intensity,
                     confidence=mind.certainty, related_event_ids=list(dict.fromkeys(sources)))
    _write(db, m, "ADD", req.session_id, req.turn_id)
    return m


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


def relationship_arc(records, day, notes, *, statuses=None):
    """Choose a starting point, a salient shift and the latest development.
    Rebuild from the live profile so that deleting a source removes its impact.
    Only exact consented accounts and verified events can supply a subject.
    """
    if statuses is None:
        statuses = {row.id: info["status"] for row, info in agenda.events(records, notes)}
    minds = {(m.session_id, m.turn_id): m.perspective for m in records if m.status == "active" and m.perspective
             and m.perspective.feeling and 0 < m.perspective.date <= day}
    eligible = [m for m in records if m.status == "active" and (m.session_id, m.turn_id) in minds
                and (m.id in statuses
                     or (notes and m.kind == "note" and m.key.startswith("moment_")))]

    def impact(m):
        p = minds[m.session_id, m.turn_id]
        peak = max(abs(getattr(p.feeling, axis))
                   for axis in ("joy", "anger", "sadness", "anxiety", "calmness", "relief"))
        return p.intensity * (peak + (p.feeling.persistence or 0)) * p.relevance

    chosen = eligible
    if len(eligible) > 4:
        # Preserve both endpoints and a live concern even when newer,
        # unrelated moments have higher intensity. Sort by insertion order.
        open_ids = {key for key, status in statuses.items() if status in ("open", "unresolved")}
        middle = eligible[1:-1]
        concern = max((m for m in middle if m.id in open_ids), key=impact, default=middle[0])
        shift = max((m for m in middle if m.id != concern.id), key=impact)
        retained = {eligible[0].id, eligible[-1].id, concern.id, shift.id}
        chosen = [m for m in eligible if m.id in retained]
    arc = []
    for m in reversed(chosen):
        p = minds[m.session_id, m.turn_id]
        shifts = p.feeling.model_dump(exclude={"closeness", "persistence"})
        moves = sorted(shifts, key=lambda k: abs(shifts[k]), reverse=True)[:2]
        source = m.value if m.kind == "relationship" else m.content[:100]
        arc.append(dict(day=p.date, source=m.testimony(p, consent=notes) or source,
                        shift={k: shifts[k] for k in moves if shifts[k]}))
    return arc, chosen
