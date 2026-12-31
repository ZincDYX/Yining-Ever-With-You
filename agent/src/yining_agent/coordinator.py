"""Atomic turn admission and idempotent postconditions for a local Unity client."""

import asyncio
import hashlib
import json
import time
from sqlite3 import Connection

import httpx
from fastapi import HTTPException

from .contracts import CATALOG, RULES, ActionResult, Receipt, TurnPlan, TurnRequest
from .psychology.policy import relationship_delivery
from .psychology.evidence import HYPOTHESES
from .memory import MemoryStore, journal, parse_statement
from .planning import MISSING, grounded, present, say, validate
from .psychology import Psychology, classify
from . import continuity, dates
from .dialogue import Dialogue
from .working import reflection
from .story import ACTIVE


def conflict(reason: str):
    raise HTTPException(409, reason)


def scrub(db: Connection, profile: str, keep: str = ""):
    """Forget all derived text, including cached plans, when evidence changes."""
    journal.purge(db, profile, keep=keep)
    db.execute("DELETE FROM delivered WHERE profile=?", (profile,))
    db.execute("DELETE FROM steps WHERE profile=?", (profile,))
    db.execute("""UPDATE turns SET plan=NULL,trace=NULL,digest=NULL,status='erased'
                  WHERE profile=? AND turn<>?""", (profile, keep))


def migrate(store):
    with store.transaction() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS turns (
            profile TEXT, session TEXT, turn TEXT, request TEXT, digest TEXT,
            status TEXT, started REAL, plan TEXT, trace TEXT,
            PRIMARY KEY(profile,turn), UNIQUE(profile,request))""")
        db.execute("""CREATE TABLE IF NOT EXISTS delivered (
            profile TEXT, turn TEXT, revision INTEGER, cue TEXT, PRIMARY KEY(profile,turn),
            FOREIGN KEY(profile,turn) REFERENCES turns(profile,turn) ON DELETE CASCADE)""")
        db.execute("""CREATE TABLE IF NOT EXISTS player_identity (
            profile TEXT PRIMARY KEY, display_name TEXT NOT NULL, gender TEXT NOT NULL)""")
        if "address_style" not in {r[1] for r in db.execute("PRAGMA table_info(player_identity)")}:
            db.execute("ALTER TABLE player_identity ADD COLUMN address_style TEXT NOT NULL DEFAULT 'name'")
        db.execute("""CREATE TABLE IF NOT EXISTS dates (
            profile TEXT PRIMARY KEY, day INTEGER, phase TEXT, ending TEXT)""")
        if "date_number" not in {r[1] for r in db.execute("PRAGMA table_info(turns)")}:
            db.execute("ALTER TABLE turns ADD COLUMN date_number INTEGER NOT NULL DEFAULT 0")
        db.execute("CREATE INDEX IF NOT EXISTS turns_visit ON turns(profile,date_number)")
        db.execute("""CREATE TABLE IF NOT EXISTS steps (
            profile TEXT, turn TEXT, step INTEGER, action TEXT, state TEXT,
            revision INTEGER, receipt TEXT, event TEXT, receipt_digest TEXT,
            PRIMARY KEY(profile,action), UNIQUE(profile,event),
            FOREIGN KEY(profile,turn) REFERENCES turns(profile,turn) ON DELETE CASCADE)""")


def digest(model):
    return hashlib.sha256(model.model_dump_json().encode()).hexdigest()


class Coordinator:
    def __init__(self, store: MemoryStore, provider, mode: str, source: str):
        migrate(store)
        self.preview = None
        self.store, self.provider, self.mode, self.source = store, provider, mode, source
        self.psy = Psychology(store)
        self.pending = {}
        self.dialogue = Dialogue(self)
        if not self.review_enabled:
            with store.transaction() as db:
                journal.purge(db)

    @property
    def review_enabled(self):
        return (self.mode == "FullSystem" and getattr(self.provider, "notes", False)
                and self.dialogue.uses_episodes())

    def prepare(self, db, req):
        dates.require_date(db, req)
        profile, turn = req.profile_id, req.turn_id
        now = self.store.now().timestamp()
        db.execute("""UPDATE turns SET status='timed_out'
                      WHERE profile=? AND status IN ('pending','acting') AND started<?""",
                   (profile, now - RULES.turn_timeout_seconds))
        old = db.execute("SELECT * FROM turns WHERE profile=? AND (turn=? OR request=?)",
                         (profile, turn, req.request_id)).fetchone()
        if old:
            if old["digest"] == digest(req) and old["status"] in ("done", "acting"):
                plan = TurnPlan.model_validate_json(old["plan"])
                trace = json.loads(old["trace"]) if old["trace"] else {}
                if trace.get("oral_finalized") or trace.get("whole_preview"):
                    # Reuse the persisted playback boundary. Only an actual early
                    # release may be republished as an opening and final pair.
                    from . import live, reactions
                    live.keep_whole()
                    if trace.get("oral_finalized"):
                        reactions.publish(plan)
                return plan
            conflict("stale_or_duplicate")
        if db.execute("SELECT 1 FROM turns WHERE profile=? AND status IN ('pending','acting')",
                      (profile,)).fetchone():
            conflict("turn_in_progress")
        db.execute("INSERT INTO turns VALUES(?,?,?,?,?,'pending',?,NULL,NULL,?)",
                   (profile, req.session_id, turn, req.request_id, digest(req), now, req.date_number))
        return None

    def evidence(self, db, req, event=None, prior=None, *, decision=None):
        text = "" if req.input.source in ("gaze", "point") else req.input.text
        args = (db, req.profile_id, req.session_id, req.turn_id, text)
        if decision is None:
            op = (self.store.learn(*args) if self.mode != "NoMemory"
                  else parse_statement(text).operation)
            kind = classify(text)
        else:
            event, prior = decision.event, decision.prior
            kind = event
            if self.mode == "NoMemory":
                op = "NO_OP"
            elif decision.note:
                op = self.store.remember_note(*args[:4], decision.note, decision.quote,
                                              decision.statement.operation)
            else:
                op = self.store.learn(*args, statement=decision.statement)
            if self.mode == "FullSystem" and (decision.additional or decision.notes and self.provider.notes):
                # The enclosing transaction (including preview/rollback) covers
                # all owners. A replayed request never reapplies the bundle.
                ops = [op]
                for statement in decision.additional:
                    ops.append(self.store.learn(*args, statement=statement, additional=True))
                for n in decision.notes if self.provider.notes else ():
                    ops.append(self.store.remember_note(*args[:4], n.key, n.quote, n.operation, report=n.report))
                op = next(code for code in ("CORRECT", "UPDATE", "CLARIFY", "ADD", "NO_OP") if code in ops)
        if decision and self.mode == "FullSystem":
            for topic in (decision.room_pointer, decision.room_topic):
                if topic:
                    self.store.record_topic(db, req, topic)
        if decision and decision.accepted and self.mode == "FullSystem":
            from .memory import ledger
            decision.outcomes = tuple(ledger.apply(self.store, db, req, claim, self.provider.notes)
                                      for claim in decision.accepted)
            op = next((k for k in ("CORRECT", "UPDATE", "CLARIFY", "ADD") if k in decision.outcomes), op)
        if op in ("DELETE", "CORRECT") or kind in ("clarification", "denial"):
            scrub(db, req.profile_id, req.turn_id)
        topic = decision.commitment if decision and event == "promise" else ""
        if event and prior:
            topic = "d" + str(req.date_number) + "_" + prior.value
            if any(m.key == topic and m.value == event for m in self.store.list(db, req.profile_id)):
                event = None
        testimony = ""
        if (decision and self.provider.notes and continuity.enabled()
                and req.input.source in ("text", "asr")):
            # An independently reviewed episode may attach the same words to
            # its event. The live reader can also attest the words alone.
            testimony = decision.testimony or (decision.event_quote if event in HYPOTHESES else "")
        details = dict(story_event=event, topic=topic,
                       parent=prior.id if event and prior else decision.parent if decision else None,
                       linked=bool(decision and decision.episode), day=req.date_number,
                       event_quote=decision.event_quote if decision and self.provider.notes else "",
                       testimony=testimony,
                       interpret_text=decision is None, contested=bool(decision and decision.contested))
        admitted = None
        if self.mode == "FullSystem":
            # The event and its appraisal are one change. Publishing an intermediate
            # snapshot here would force a full replay as soon as the appraisal lands.
            if event or testimony or decision is None:
                admitted = self.psy.record(*args, **details)
            if decision:
                decision.event_recorded = bool(admitted and not admitted.is_statement)
                decision.testimony_recorded = bool(admitted and (admitted.is_statement or
                    testimony and admitted.kind == "hypothesis" and admitted.related_event_ids))
                decision.reflection_recorded = bool(
                    decision.mind and reflection(db, self.store, req, decision, self.provider.notes)
                )
            state = self.psy.state(db, req.profile_id)
        else:
            state = self.psy.react(*args, mode=self.mode, **details)
        expression = self.psy.express(state)
        if (decision is not None and admitted and admitted.id in state.source_event_ids
                and not decision.action and req.input.source not in ("point", "gaze")):
            parents = self.store.by_id(db, req.profile_id, admitted.related_event_ids)
            parent = parents[0].value if len(parents) == 1 and parents[0].kind == "relationship" else None
            expression = relationship_delivery(state, expression, admitted.value, parent)
        if decision and decision.direction:
            expression = expression.model_copy(update=decision.direction)
        return op, state, expression

    async def turn(self, req: TurnRequest) -> TurnPlan:
        if req.input.source == "ambient" and (not req.date_number or req.world.senses is None
                or self.mode != "FullSystem" or not getattr(self.provider, "semantic", False)):
            conflict("ambient_requires_live_date")
        if getattr(self.provider, "semantic", False):
            return await self.dialogue.turn(req)
        started = time.perf_counter()
        profile, turn = req.profile_id, req.turn_id
        key = (profile, turn)
        with self.store.transaction() as db:
            old = self.prepare(db, req)
            if old:
                return old
            # Rehearse evidence under a savepoint. No SQLite lock survives an await.
            db.execute("SAVEPOINT preview")
            p = event = prior = None
            if req.date_number:
                p, event, prior = dates.story_action(req, self.store.list(db, profile), self.store.now())
            op, state, expression = self.evidence(db, req, event, prior)
            db.execute("ROLLBACK TO preview")
            db.execute("RELEASE preview")
            rows = self.store.explain(db, profile, req.input.text, self.mode)
            records = [c.memory for c in rows if c.selected]
            before = self.psy.state(db, profile) if self.mode == "FullSystem" else None
        label = self.provider.name
        needs_provider = False
        error = ""
        if p is None:
            p = grounded(req, records, op, expression, self.store.now())
        retrieval_ms = round((time.perf_counter() - started) * 1000, 3)
        try:
            if p is None:
                needs_provider = True
                future = asyncio.create_task(self.provider.propose(req, records, state, expression))
                self.pending[key] = future
                p = await asyncio.wait_for(future, RULES.provider_timeout_seconds)
            elif not label.startswith("mock"):
                label = "local:grounded"
            validate(req, p, records, generated=needs_provider)
        except asyncio.CancelledError:
            self.cancel(profile, req.session_id, turn)
            conflict("cancelled")
        except (ValueError, TypeError, AttributeError, KeyError, IndexError, httpx.HTTPError,
                asyncio.TimeoutError, TimeoutError, OSError) as exc:
            error = type(exc).__name__
            label = "fallback:" + error
            if isinstance(exc, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException)):
                p = say("抱歉，剛剛等太久了。我們再試一次好嗎？")
            elif not needs_provider or str(exc) == "unavailable_action":
                p = say(MISSING)
            else:
                p = say("剛剛沒辦法好好回應你，讓我再試一次好嗎？")
        finally:
            self.pending.pop(key, None)
        with self.store.transaction() as db:
            current = db.execute("SELECT status FROM turns WHERE profile=? AND turn=?", key).fetchone()
            if not current or current[0] != "pending":
                conflict("stale_turn")
            if not error:
                op, state, expression = self.evidence(db, req, event, prior)
            plan = present(req, p, expression, label)
            elapsed = round((time.perf_counter() - started) * 1000, 3)
            delta = {k: round(v - before.relationship[k], 5)
                     for k, v in state.relationship.items()} if before else {}
            trace = dict(provider=label, mode=self.mode, source=req.input.source, operation=op,
                         strategy=expression.strategy, relationship_delta=delta,
                         retrieved=[m.id for m in records],
                         candidates=[dict(id=c.memory.id, score=round(c.score, 4),
                                          reason=c.reason, selected=c.selected) for c in rows[:20]],
                         error=error, retrieval_ms=retrieval_ms, elapsed_ms=elapsed,
                         summary=f"{label} / {op} / {expression.strategy} / {len(records)} refs / {elapsed} ms")
            if prior:
                trace.update(story_ref=prior.id, story_event=event)
            if op in ("DELETE", "CORRECT") or classify(req.input.text) in ("clarification", "denial"):
                trace.update(retrieved=[], candidates=[], relationship_delta={})
            self.finish(db, req, plan, trace)
            return plan

    @staticmethod
    def finish(db, req, plan, trace):
        key = req.profile_id, req.turn_id
        for index, action in enumerate(plan.actions):
            db.execute("INSERT INTO steps VALUES(?,?,?,?,'planned',?,NULL,NULL,NULL)",
                       (*key, index, action.action_id, req.world.revision))
        db.execute("UPDATE turns SET status=?,plan=?,trace=? WHERE profile=? AND turn=?",
                   ("acting" if plan.actions else "done", plan.model_dump_json(), json.dumps(trace), *key))

    def cancel(self, profile, session, turn):
        with self.store.transaction() as db:
            row = db.execute("""UPDATE turns SET status='cancelled' WHERE profile=? AND session=?
                                AND turn=? AND status IN ('pending','acting')""",
                             (profile, session, turn))
            if row.rowcount:
                self.dialogue.interrupt(db, profile, session, turn)
                task = self.pending.get((profile, turn))
                if task:
                    task.cancel()
        return {"cancelled": bool(row.rowcount)}

    def result(self, r: ActionResult) -> Receipt:
        """Accept progress or one terminal receipt. A late event cannot trigger new speech."""
        _, _, _, DATES = ACTIVE.get()
        key = (r.profile_id, r.turn_id)
        with self.store.transaction() as db:
            t = db.execute("SELECT * FROM turns WHERE profile=? AND turn=? AND session=?",
                           (*key, r.session_id)).fetchone()
            if not t or not t["plan"]:
                conflict("unknown_turn")
            plan = TurnPlan.model_validate_json(t["plan"])
            step = db.execute("SELECT * FROM steps WHERE profile=? AND turn=? AND action=?",
                              (*key, r.action_id)).fetchone()
            if plan.plan_id != r.plan_id or not step:
                conflict("wrong_plan")
            if step["receipt_digest"] == digest(r):
                return Receipt.model_validate_json(step["receipt"])
            if step["state"] not in ("planned", "accepted", "running"):
                conflict("terminal_result")
            if step["state"] == "running" and r.status == "accepted":
                conflict("invalid_transition")
            if db.execute("SELECT 1 FROM steps WHERE profile=? AND turn=? AND step<? AND state!='succeeded'",
                          (*key, step["step"])).fetchone():
                conflict("out_of_order")
            action = plan.actions[step["step"]]
            late = (t["status"] != "acting" or
                    self.store.now().timestamp() - t["started"] > RULES.turn_timeout_seconds)
            if late and r.status != "succeeded":
                conflict("closed_turn")
            if r.status != "succeeded" and r.observed_events:
                conflict("unexpected_observation")
            event_id = None
            speech = ""
            terminal = r.status not in ("accepted", "running")
            if r.status == "succeeded":
                if not r.observed_events or r.reason_code:
                    conflict("observation_required")
                event = r.observed_events[0]
                if (event.target_id != action.target_id or event.action != action.type
                        or "yining" not in event.participants
                        or len(set(event.participants)) != len(event.participants)):
                    conflict("invalid_observation")
                expected = step["revision"] + int(action.type == "toggle")
                if r.world_revision != expected:
                    conflict("stale_world")
                if db.execute("SELECT 1 FROM steps WHERE profile=? AND event=?",
                              (r.profile_id, event.event_id)).fetchone():
                    conflict("reused_event")
                event_id = event.event_id
                name = CATALOG[action.target_id].name
                if action.type == "toggle":
                    speech = "燈亮了。" if event.active else "燈關了。"
                    shared = "以寧開了燈，玩家在場。" if event.active else "以寧關了燈，玩家在場。"
                else:
                    speech = f"我指的是{name}。" if action.type == "point_at" else f"我看到{name}了。"
                    shared = {
                        "point_at": f"以寧指了{name}給玩家看。",
                        "inspect": f"以寧和玩家一起看過{name}。",
                        "look_at": f"以寧看向了{name}，玩家在場。",
                    }[action.type]
                if (not late and action.type != "inspect" and not plan.speech_before
                        and len(plan.actions) == 1 and t["trace"]):
                    from .scene_delivery import result_line
                    speech = result_line(json.loads(t["trace"]), event) or speech
                if self.mode != "NoMemory":
                    if (t["date_number"] and action.type == "inspect" and action.target_id in DATES.objects
                            and not late and "player" in event.participants):
                        known = dates.heard_records(self.store.list(db, r.profile_id))
                        again = any(m.value == action.target_id for m in known)
                        speech = DATES.objects[action.target_id][int(again)]
                    self.store.observe(db, r.profile_id, r.session_id, r.turn_id, day=t["date_number"],
                                       event_id=event_id,
                                       action_id=r.action_id, actor=event.actor, target_id=event.target_id,
                                       action=event.action, participants=event.participants,
                                       world_revision=r.world_revision, content=shared, source_kind=self.source)
                db.execute("UPDATE steps SET revision=? WHERE profile=? AND turn=? AND step>?",
                           (r.world_revision, *key, step["step"]))
            elif terminal:
                speech = "這一步沒能完成，我們可以再試一次。"
            receipt = Receipt(status=r.status, speech_after="" if late else speech, reconciled=late)
            db.execute("""UPDATE steps SET state=?,receipt=?,event=?,receipt_digest=?
                          WHERE profile=? AND turn=? AND action=?""",
                       (r.status, receipt.model_dump_json(), event_id, digest(r), *key, r.action_id))
            if terminal and (late or r.status != "succeeded" or step["step"] == len(plan.actions) - 1):
                status = "closed" if late or r.status != "succeeded" else "done"
                db.execute("UPDATE turns SET status=? WHERE profile=? AND turn=?", (status, *key))
        if terminal and not late and self.mode != "NoMemory":
            self.dialogue.working.observe_result(r, action)
        return receipt
