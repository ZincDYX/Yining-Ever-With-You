"""Two model calls, with an uncommitted local appraisal in between."""
import asyncio
from collections import OrderedDict
from threading import Lock
from time import perf_counter

import httpx
from fastapi import HTTPException

from . import semantic
from .planning import present, say, validate
from .providers import layers
from .story import ACTIVE


def elapsed(start):
    return round((perf_counter() - start) * 1000, 2)


def check_pending(db, req):
    row = db.execute("SELECT status FROM turns WHERE profile=? AND turn=? AND session=?",
                     (req.profile_id, req.turn_id, req.session_id)).fetchone()
    if not row or row[0] != "pending":
        raise HTTPException(409, "stale_turn")


def error_code(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return "http_" + str(exc.response.status_code)
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(exc, ValueError) and str(exc) in (
        "incomplete_response", "unknown_memory", "untrusted_speech", "unsupported_recollection",
        "unavailable_action", "invalid_interpretation", "invalid_content", "oversized_response"
    ):
        return str(exc)
    return type(exc).__name__


class Dialogue:
    def __init__(self, core):
        self.core = core
        self.history = OrderedDict()
        self.lock = Lock()

    def forget(self, profile):
        with self.lock:
            self.history.pop(profile, None)

    def recent(self, req):
        with self.lock:
            stored = self.history.get(req.profile_id)
            if stored:
                session, day, revision, at, turns = stored
                if ((session, day, revision) == (req.session_id, req.date_number, ACTIVE.get()[0].revision)
                        and perf_counter() - at < 900):
                    return turns
                self.history.pop(req.profile_id, None)
        return []

    def remember(self, req, plan, decision):
        if self.core.mode == "NoMemory" or decision.replaces:
            self.forget(req.profile_id)
            return
        if semantic.PRIVATE.search(req.input.text) or semantic.INSTRUCTION.search(req.input.text):
            return
        turns = self.recent(req)[-3:] + [dict(player=req.input.text[:240], yining=plan.speech_before)]
        with self.lock:
            self.history[req.profile_id] = (req.session_id, req.date_number, ACTIVE.get()[0].revision,
                                            perf_counter(), turns)
            self.history.move_to_end(req.profile_id)
            if len(self.history) > 32:
                self.history.popitem(last=False)

    async def draft(self, req, trace):
        core = self.core
        player, profile = req.input.text, req.profile_id
        recent = self.recent(req)
        with core.store.transaction() as db:
            check_pending(db, req)
            records = core.store.list(db, profile) if core.mode != "NoMemory" else []
            scene = semantic.scene(req, records, core.store.now())
        trace["phase"] = "interpret"
        started = perf_counter()
        frame = await core.provider.interpret(player, recent, scene)
        trace["interpret_ms"] = elapsed(started)
        trace["phase"] = "appraise"
        started = perf_counter()
        with core.store.transaction() as db:
            check_pending(db, req)
            now = core.store.now()
            decision = semantic.decide(frame, req, records, now, core.provider.notes)
            before = core.psy.state(db, profile) if core.mode == "FullSystem" else core.psy.updater.initial(now)
            query = player + " " + frame.search
            if frame.historical:
                query += " 以前喜歡"
            if decision.prior:
                query += " " + decision.prior.value
            # Look up durable IDs before the preview. Preview IDs cannot be cited.
            rows = core.store.explain(db, profile, query, core.mode)
            candidates = semantic.valid_records([c.memory for c in rows if c.selected
                                                  and (core.provider.notes or c.memory.kind != "note")])
            if core.provider.notes and frame.note != "none":
                # A semantically requested pet or goal can have no character
                # overlap with the stored quote and otherwise miss the top six.
                note = next((c.memory for c in rows if c.memory.kind == "note" and c.memory.key == frame.note
                             and c.memory.status == "active" and c.memory.valid_from <= now), None)
                if note:
                    candidates = [note] + [m for m in candidates if m.id != note.id]
            if decision.prior:
                candidates = [decision.prior] + [m for m in candidates if m.id != decision.prior.id]
            db.execute("SAVEPOINT proposed")
            try:
                op, after, expression = core.evidence(db, req, decision=decision)
                live = {m.id for m in core.store.list(db, profile)} if core.mode != "NoMemory" else set()
                candidates = [m for m in candidates if m.id in live or
                              (frame.historical and m.status == "superseded" and not decision.replaces)][:6]
                if decision.event and core.mode == "FullSystem":
                    accepted = any(m.turn_id == req.turn_id and m.value == decision.event
                                   for m in core.store.list(db, profile))
                    if not accepted:
                        decision.reason = "no_new_event"
                        decision.event = None
            finally:
                db.execute("ROLLBACK TO proposed")
                db.execute("RELEASE proposed")
        evidence = [dict(ref=f"m{i}", source=m.source_kind, status=m.status,
                         time=m.created_at.isoformat(timespec="minutes"), temporary=bool(m.expires_at),
                         content=m.content) for i, m in enumerate(candidates)]
        proposed = dict(event=decision.event, operation=op, reason=decision.reason,
                        preference=decision.statement.value, note=decision.note,
                        action=decision.action.model_dump() if decision.action else None)
        data = dict(player=player, recent=[] if decision.replaces else recent,
                    scene=scene, evidence=evidence, before=layers(before), after=layers(after),
                    proposed=proposed, detail=decision.detail, strategy=expression.strategy)
        trace.update(retrieval_ms=elapsed(started), phase="respond")
        started = perf_counter()
        reaction = await core.provider.respond(data)
        trace.update(response_ms=elapsed(started), phase="validate")
        decision, proposal = semantic.reply(reaction, decision, candidates)
        validate(req, proposal, candidates)
        return proposal, decision, candidates

    async def turn(self, req):
        core = self.core
        key = req.profile_id, req.turn_id
        started = perf_counter()
        with core.store.transaction() as db:
            previous = core.prepare(db, req)
            if previous:
                return previous
        trace = dict(mode=core.mode, source=req.input.source, phase="start", error="", retrieval_ms=0)
        label = core.provider.name
        task = asyncio.create_task(self.draft(req, trace))
        core.pending[key] = task
        try:
            proposal, decision, candidates = await asyncio.wait_for(task, core.provider.budget)
        except asyncio.CancelledError:
            core.cancel(req.profile_id, req.session_id, req.turn_id)
            raise HTTPException(409, "cancelled") from None
        except (ValueError, TypeError, KeyError, IndexError, RecursionError,
                httpx.HTTPError, OSError, asyncio.TimeoutError) as exc:
            trace["error"] = error_code(exc)
            label = "fallback:" + trace["error"]
            proposal = say("剛才沒能好好接上你的話，等一下再試試好嗎？")
            decision, candidates = semantic.Decision(), []
        finally:
            core.pending.pop(key, None)
        with core.store.transaction() as db:
            check_pending(db, req)
            before = core.psy.state(db, req.profile_id)
            if trace["error"]:
                op, state, expression = "NO_OP", before, core.psy.express(before)
            else:
                active = {m.id for m in core.store.list(db, req.profile_id)}
                if any(m.status == "active" and m.id not in active for m in candidates):
                    trace["error"] = "expired_evidence"
                    label = "fallback:expired_evidence"
                    proposal = say("等一下，這件事我想再跟你確認一下。")
                    decision, candidates = semantic.Decision(), []
                    op, state, expression = "NO_OP", before, core.psy.express(before)
                else:
                    op, state, expression = core.evidence(db, req, decision=decision)
                    trace["phase"] = "done"
            plan = present(req, proposal, expression, label)
            changes = {k: round(v - before.relationship[k], 5) for k, v in state.relationship.items()}
            trace.update(provider=label, operation=op, strategy=expression.strategy,
                         relationship_delta=changes, story_event=decision.event, constraint=decision.reason,
                         retrieved=[m.id for m in candidates], candidates=[], elapsed_ms=elapsed(started))
            trace["summary"] = (f"{label} / {decision.event or '-'} / {op} / {expression.strategy}"
                                f" / {len(plan.memory_refs)} refs / {trace['elapsed_ms']} ms")
            core.finish(db, req, plan, trace)
            if not trace["error"] and decision.reason not in ("review_declined", "unreliable_input"):
                self.remember(req, plan, decision)
            return plan
