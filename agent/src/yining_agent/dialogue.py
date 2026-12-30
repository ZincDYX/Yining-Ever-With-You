"""Model-led dialogue with a reversible appraisal and an independent evidence review."""
import asyncio
import json
from collections import OrderedDict
from threading import Lock
from time import perf_counter

import httpx
from fastapi import HTTPException

from . import continuity, reactions, recall, semantic, timing
from .memory import journal
from .review_stream import finish
from .planning import present, say, validate
from .providers import layers
from .psychology.policy import PERFORMANCE
from .story import ACTIVE
from .working import WorkingSet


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
        "unavailable_action", "invalid_interpretation", "invalid_content", "oversized_response",
        "echoed_input", "unused_preference", "wrong_speaker", "invalid_ranking", "expired_evidence",
        "invalid_reading", "invalid_judgment", "unreliable_input", "review_ooc", "review_echo",
        "review_owner", "review_time", "review_missing"
    ):
        return str(exc)
    if isinstance(exc, ValueError) and str(exc) in {
            "review_unsupported", "review_misattributed", "review_unwanted", "review_premature"}:
        return str(exc)
    return type(exc).__name__


def fallback_label(error):
    """Keep suppressed requests separate in traces, but share Unity's busy state."""
    busy = {"RateLimited": "http_429", "ServiceUnavailable": "http_503"}
    return "fallback:" + busy.get(error, error)


POST_SPEECH_SECONDS = 7.5


async def await_decision(task, budget, trace):
    """Keep the original turn timeout and the Unity terminal-frame deadline."""
    signal = reactions.opening_signal()
    if signal is None:
        return await asyncio.wait_for(task, budget)
    start = perf_counter()
    try:
        done, _ = await asyncio.wait((signal, task), timeout=budget, return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            return task.result()
        if not done:
            raise asyncio.TimeoutError
        # Unity waits up to ten seconds for the matching terminal frame.
        left = min(POST_SPEECH_SECONDS, budget - (perf_counter() - start))
        trace["post_speech_budget_ms"] = round(max(0, left) * 1000)
        return await asyncio.wait_for(task, left)
    finally:
        if not task.done():
            await finish(task)


def input_receipt(decision, trace, mode):
    """Record independently committed channels, never infer one from another."""
    enabled = mode == "FullSystem"
    incomplete = any(trace.get(k) for k in (
        "incomplete_input", "input_deferred", "coverage_failure", "invalid_claims", "incomplete_bindings"
    ))
    outcomes = decision.outcomes if enabled else ()
    written = sum(code in {"ADD", "UPDATE", "CORRECT"} for code in outcomes)
    unchanged = outcomes.count("NO_OP")
    rejected = len(outcomes) - written - unchanged
    incomplete |= any(s not in ("confirmed", "relationship", "merged") for s in trace.get("claims", ()))
    receipt = dict(
        staged=bool(trace.get("input_staged")),
        attempted=len(outcomes), written=written, unchanged=unchanged, rejected=rejected,
        unresolved=bool(incomplete or rejected),
        event_authorized=bool(enabled and decision.event),
        event_recorded=bool(enabled and decision.event_recorded),
        affect_recorded=bool(enabled and decision.reflection_recorded),
        disputed=trace.get("event_check") == "disagreement",
    )
    if enabled and decision.testimony_recorded:
        receipt["testimony_recorded"] = True
    return receipt


class Dialogue:
    def __init__(self, core):
        self.core = core
        self.working = WorkingSet()
        self.history = OrderedDict()
        self._inputs = {}
        self.lock = Lock()

    def forget(self, profile):
        self.working.forget(profile)
        with self.lock:
            self.history.pop(profile, None)

    def recent(self, req):
        with self.lock:
            stored = self.history.get(req.profile_id)
            if stored:
                session, day, revision, at, turns, last_id = stored
                if ((session, day, revision) == (req.session_id, req.date_number, ACTIVE.get()[0].revision)
                        and perf_counter() - at < 900):
                    return turns, last_id
                self.history.pop(req.profile_id, None)
        return [], None

    def remember(self, req, plan, decision):
        if (self.core.mode == "NoMemory" or semantic.PRIVATE.search(req.input.text)
                or semantic.INSTRUCTION.search(req.input.text)):
            self.forget(req.profile_id)
            return
        # A correction clears both sides of the exchange. Only the opaque id
        # survives, so an independently retrieved active record can be dated.
        turns = []
        if not decision.replaces:
            recent, _ = self.recent(req)
            turns = recent[-3:] + [dict(player=req.input.text[:240], yining=plan.speech_before)]
        with self.lock:
            self.history[req.profile_id] = (req.session_id, req.date_number, ACTIVE.get()[0].revision,
                                            perf_counter(), turns, req.turn_id)
            self.history.move_to_end(req.profile_id)
            if len(self.history) > 32:
                self.history.popitem(last=False)

    async def draft(self, req, trace):
        core = self.core
        if req.world.senses is not None and core.mode in ("FullSystem", "NoMemory"):
            from . import acting
            return await acting.draft(self, req, trace, check_pending)
        passive = req.input.source in ("point", "gaze")
        player, profile = ("" if passive else req.input.text), req.profile_id
        recent, last_id = self.recent(req)
        with core.store.transaction() as db:
            check_pending(db, req)
            records = core.store.list(db, profile) if core.mode != "NoMemory" else []
            observed_at = core.store.now()
            scene = semantic.scene(req, records, observed_at)
        trace["phase"] = "interpret"
        started = perf_counter()
        if passive:
            # Pointing is a sensor observation, never a player's invented utterance.
            frame = semantic.Interpretation(
                speaker="self", event="none", confidence=1., quote="", operation="none", preference="",
                note="none", search=scene["pointing"] or "", historical=False,
                target=scene["pointing"] or "", action="inspect")
        else:
            frame = await core.provider.interpret(player, recent, scene)
        trace["interpret_ms"] = elapsed(started)
        trace["phase"] = "retrieve"
        started = perf_counter()
        with core.store.transaction() as db:
            check_pending(db, req)
            records = core.store.list(db, profile, history=frame.historical) if core.mode != "NoMemory" else []
            decision = semantic.decide(frame, req, records, observed_at, core.provider.notes)
            pool = recall.eligible(records, frame, decision, core.store.now(), core.provider.notes)
            if passive:
                pool = [m for m in pool if frame.target and frame.target in m.object_ids]
        candidates = await recall.retrieve(core.provider, player, frame, decision, pool, trace)
        trace["phase"] = "appraise"
        with core.store.transaction() as db:
            check_pending(db, req)
            now = core.store.now()
            if candidates:
                current = core.store.list(db, profile, history=frame.historical)
                valid = recall.eligible(current, frame, decision, now, core.provider.notes)
                if any(m not in valid for m in candidates):
                    raise ValueError("expired_evidence")
            before = core.psy.state(db, profile) if core.mode == "FullSystem" else core.psy.updater.initial(now)
            db.execute("SAVEPOINT proposed")
            try:
                op, after, expression = core.evidence(db, req, decision=decision)
                live = {m.id for m in core.store.list(db, profile)} if core.mode != "NoMemory" else set()
                candidates = [m for m in candidates if m.id in live or
                              (frame.historical and m.status == "superseded" and not decision.replaces)]
                if decision.event and core.mode == "FullSystem":
                    accepted = any(m.turn_id == req.turn_id and m.value == decision.event
                                   for m in core.store.list(db, profile))
                    if not accepted:
                        decision.reason = "no_new_event"
                        decision.event = None
            finally:
                db.execute("ROLLBACK TO proposed")
                db.execute("RELEASE proposed")
        evidence = [dict(ref=f"m{i}", kind=m.kind, source=m.source_kind, status=m.status,
                         time=m.created_at.isoformat(timespec="minutes"), temporary=bool(m.expires_at),
                         content=m.content) for i, m in enumerate(candidates)]
        for item, record in zip(evidence, candidates):
            if last_id and record.turn_id == last_id and record.status == "active":
                item["previous_exchange"] = True
                if record.kind == "relationship":
                    item["relationship_event"] = record.value
            if record.key == "heard" and record.value in scene["told"]:
                item["heard"] = scene["told"][record.value]
            if record.kind == "preference":
                item["player_preference"] = record.value
        proposed = dict(event=decision.event, operation=op, reason=decision.reason,
                        preference=decision.statement.value, note=decision.note,
                        action=decision.action.model_dump() if decision.action else None)
        backstory = {f"c{i}": fact for i, fact in enumerate(ACTIVE.get()[2].canonical_backstory)}
        data = dict(speaker=frame.speaker, backstory=backstory,
                    recent=[] if decision.replaces or passive else recent,
                    scene=scene, evidence=evidence, before=layers(before), after=layers(after),
                    proposed=proposed, detail=decision.detail, strategy=expression.strategy, player=player)
        if expression.strategy in PERFORMANCE:
            data["performance"] = (PERFORMANCE[expression.strategy] +
                                   " 情緒放在停頓和用字裡。提到剛才的事要有對應證據並引用。不威脅、命令或監視。提案錯誤先澄清。")
        if decision.reason == "recommend":
            choices = recall.options(req, candidates)
            data["options"] = [dict(ref=o["ref"], name=o["name"]) for o in choices]
        trace.update(retrieval_ms=elapsed(started), phase="respond")
        started = perf_counter()
        reaction = await core.provider.respond(data)
        if "options" in data:
            decision.action = recall.bind(reaction, choices)
            proposed["action"] = decision.action.model_dump() if decision.action else None
        # Authored history can support a line, never a player's memory or a physical action.
        canon = [ref for ref in backstory if ref in reaction.refs]
        if canon:
            trace["canon_refs"] = canon
            reaction = reaction.model_copy(update={"refs": [r for r in reaction.refs if r not in canon]})
        trace.update(response_ms=elapsed(started), phase="validate")
        rewrite = getattr(core.provider, "rewrite_spoken_line", None)
        editable = (rewrite and reaction.accept and not (reaction.refs or canon or passive or decision.action)
                    and not decision.note and not decision.statement.value
                    and op == "NO_OP" and not decision.prior and not decision.detail)

        async def redraft(reason):
            with core.store.transaction() as db:
                check_pending(db, req)
            edit = await rewrite(player, data.get("performance", ""), reason)
            trace["spoken_redraft"] = reason
            return reaction.model_copy(update={"speech": edit.speech})

        # A repeated greeting is not a reply. Keep the proposal and its evidence
        # immutable, then apply the same validation and independent review.
        if editable and semantic.echoes_player(reaction.speech, player):
            reaction = await redraft("echoed_input")
        try:
            decision, proposal = semantic.reply(reaction, decision, candidates, player, cited_canon=bool(canon))
        except ValueError as exc:
            # Only the explicitly managed on-device runtime can incur this extra call.
            # A rewrite cannot create new evidence or authorize actions or relationship events.
            if (str(exc) != "wrong_speaker" or not getattr(core.provider, "local_revision", False)
                    or not reaction.accept or decision.event or decision.action or decision.note):
                raise
            facts = [row for row in evidence if row["ref"] in reaction.refs and "player_preference" in row]
            if len(facts) + bool(decision.statement.value) != 1:
                raise
            with core.store.transaction() as db:
                check_pending(db, req)
            trace.update(phase="reattribute", local_revision=True)
            if set(reaction.refs) != {row["ref"] for row in facts}:
                raise ValueError("wrong_speaker")
            edit = await core.provider.reattribute(facts, decision.statement.value, expression.strategy)
            # The editor only controls the line. Authorization and refs remain immutable.
            reaction = reaction.model_copy(update={"speech": edit.speech})
            decision, proposal = semantic.reply(reaction, decision, candidates, player, cited_canon=bool(canon))
        validate(req, proposal, candidates)
        trace["phase"] = "verify"
        started = perf_counter()
        hero = ACTIVE.get()[1]
        audit = dict(speaker=frame.speaker, canon=[backstory[ref] for ref in canon],
                     character=hero.identity.model_dump(),
                     interests=hero.interests, player=player, source=req.input.source, speech=proposal.speech_before,
                     cited=[row for row in evidence if row["ref"] in reaction.refs],
                     layout=scene["layout"], visible=[obj["name"] for obj in scene["objects"]],
                     told=scene["told"], detail=decision.detail,
                     proposed=proposed if reaction.accept else None)
        with core.store.transaction() as db:
            check_pending(db, req)
        result = await core.provider.verify(audit)
        if editable and "spoken_redraft" not in trace and result.verdict in ("misattributed", "unsupported"):
            reaction = await redraft(result.verdict)
            # A failed edit sometimes just repeats the input. Permit one explicit
            # anti-echo pass, never a retry loop or a change to the proposal.
            if semantic.echoes_player(reaction.speech, player):
                reaction = await redraft("echoed_input")
            decision, proposal = semantic.reply(reaction, decision, candidates, player)
            validate(req, proposal, candidates)
            audit["speech"] = proposal.speech_before
            with core.store.transaction() as db:
                check_pending(db, req)
            result = await core.provider.verify(audit)
        trace["verify_ms"] = elapsed(started)
        if result.verdict != "ok":
            raise ValueError("review_" + result.verdict)
        return proposal, decision, candidates

    def uses_episodes(self):
        return (getattr(self.core.provider, "episodes", False)
                and self.core.mode in ("FullSystem", "NoMemory"))

    def sensed_budget(self):
        from . import episode_flow
        from .contracts import RULES

        if not getattr(self.core.provider, "semantic", False):
            return RULES.provider_timeout_seconds
        if self.uses_episodes():
            return episode_flow.turn_budget(self.core.provider)
        return self.core.provider.budget

    def _current_evidence(self, db, profile, dependencies):
        self.core.store.expire(db, profile)
        expected = {m.id: m for m in dependencies}
        return expected == {m.id: m for m in self.core.store.by_id(db, profile, expected)}

    def _apply_input(self, db, req, decision, trace):
        outcome = self.core.evidence(db, req, decision=decision)
        if trace.get("proposed_interest") and not trace.get("error"):
            continuity.bind_interest(db, self.core.store, req, decision, trace)
        if decision.episode:
            # confirmed_input is a legacy client acknowledgement. A snapshot
            # by itself does not establish coverage of the player's words.
            trace.update(fact_results=list(decision.outcomes),
                         input_receipt=input_receipt(decision, trace, self.core.mode),
                         confirmed_input=self.core.mode == "FullSystem" and bool(
                             decision.event_recorded or decision.testimony_recorded or decision.reflection_recorded or
                             any(code in ("ADD", "CORRECT", "UPDATE", "NO_OP") for code in decision.outcomes)),
                         linked_event=bool(decision.parent))
        if trace.get("error") and "CORRECT" in decision.outcomes:
            self.working.forget(req.profile_id)
        return outcome

    @staticmethod
    def _settle_input(db, req, confirmed, decision, trace):
        """Restrict or close the original input in the same transaction as its facts."""
        from .deferred import needs_review
        if needs_review(trace, decision, read_only=confirmed.read_only) and journal.restrict_pending(db, req, trace):
            trace["input_pending"] = True
        else:
            journal.discard(db, req)

    def interrupt(self, db, profile, session, turn):
        """Settle an admitted input exactly once, without authorizing the interrupted output."""
        entry = self._inputs.get((profile, turn))
        if not entry or not self.core.review_enabled:
            return
        req, confirmed, progress = entry
        if req.session_id != session:
            return
        if req.date_number:
            date = db.execute("SELECT day FROM dates WHERE profile=?", (profile,)).fetchone()
            if not date or date[0] != req.date_number:
                return
        trace = dict(progress, error="cancelled")
        decision = confirmed.decision
        if (decision and not decision.action and self._current_evidence(db, profile, confirmed.evidence)):
            self._apply_input(db, req, decision, trace)
        else:
            decision = semantic.Decision()
        self._settle_input(db, req, confirmed, decision, trace)
        # No abandoned draft, partial model response or player text in this record.
        markers = {k: trace[k] for k in ("error", "confirmed_input", "fact_results", "input_pending",
                   "rejected_units", "incomplete_bindings", "occurrence_gap", "claims",
                   "initial_claims", "supplement_status") if k in trace}
        db.execute("""UPDATE turns SET trace=? WHERE profile=? AND session=? AND turn=?
                      AND status='cancelled'""", (json.dumps(markers), profile, session, turn))

    async def turn(self, req):
        core = self.core
        key = req.profile_id, req.turn_id
        started = perf_counter()
        use_episodes = self.uses_episodes() and req.world.senses is not None
        with core.store.transaction() as db:
            previous = core.prepare(db, req)
            if previous:
                return previous
            staged = journal.stage(db, req, core.store.now(), enabled=use_episodes and core.review_enabled)
        trace = dict(mode=core.mode, source=req.input.source, phase="start", error="", retrieval_ms=0)
        label = core.provider.name
        from . import episode_flow
        from .turn_input import Confirmed
        confirmed = Confirmed(text=req.input.text if staged else "")
        if staged:
            trace["input_staged"] = True
            confirmed.checkpoint = lambda: journal.checkpoint(core.store, req, trace)
            self._inputs[key] = req, confirmed, trace
        trace.update(flow="episodes" if use_episodes else "classic",
                     output=getattr(core.provider, "output", ""),
                     effort=getattr(core.provider, "effort", ""))
        unattended = use_episodes and req.input.source == "ambient" and not req.world.senses.handed
        try:
            with timing.collect(trace):
                task = asyncio.create_task(episode_flow.run(self, req, trace, confirmed) if use_episodes
                                           else self.draft(req, trace))
                core.pending[key] = task
                budget = self.sensed_budget() if use_episodes else core.provider.budget
                trace["budget_ms"] = round(budget * 1000)
                proposal, decision, candidates = await await_decision(task, budget, trace)
        except asyncio.CancelledError:
            core.cancel(req.profile_id, req.session_id, req.turn_id)
            raise HTTPException(409, "cancelled") from None
        except (ValueError, TypeError, KeyError, IndexError, RecursionError,
                httpx.HTTPError, OSError, asyncio.TimeoutError) as exc:
            trace["error"] = error_code(exc)
            label = fallback_label(trace["error"])
            proposal = say("這次沒能確認回答的內容，請再試一次。")
            decision = semantic.Decision() if unattended else confirmed.decision or semantic.Decision()
            candidates = []
        finally:
            core.pending.pop(key, None)
            self._inputs.pop(key, None)
        updating = perf_counter()
        with core.store.transaction() as db:
            check_pending(db, req)
            before = (core.psy.updater.initial(core.store.now()) if core.mode == "NoMemory"
                      else core.psy.state(db, req.profile_id))
            if (trace.get("isolated") or trace.get("response_only") and not candidates
                    or trace["error"] and (unattended or not confirmed.decision)):
                op, state, expression = "NO_OP", before, core.psy.express(before)
            else:
                dependencies = confirmed.evidence or candidates
                if not self._current_evidence(db, req.profile_id, dependencies):
                    trace["error"] = "expired_evidence"
                    label = "fallback:expired_evidence"
                    proposal = say("記憶已變動，請重試。")
                    decision, candidates = semantic.Decision(), []
                    op, state, expression = "NO_OP", before, core.psy.express(before)
                elif trace.get("response_only"):
                    # Read-only delivery must recheck dependencies inside the
                    # commit transaction even if state review was unavailable.
                    op, state, expression = "NO_OP", before, core.psy.express(before)
                else:
                    op, state, expression = self._apply_input(db, req, decision, trace)
                    trace["phase"] = "input_only" if trace["error"] else "done"
            opening = reactions.published()
            plan = opening or present(req, proposal, expression, label)
            if opening:
                # Even a late storage conflict must not contradict words that
                # reached Unity. Keep state errors explicit in the private trace.
                trace["oral_finalized"] = True
                label = plan.provider
                if trace["error"]:
                    trace["state_error"] = trace["error"]
                decision.links = tuple(plan.memory_refs)
                decision.embodied = True
            if trace["error"] and unattended:
                # No player input to retry. Keep the fallback provider and trace
                # for diagnostics, without performing or remembering the draft.
                trace["initiative_failure"] = True
                plan.speech_before = ""
                plan.initiative = "wait"
            if not opening and trace.get("confirmed_input") and trace.get("phase") == "input_only":
                plan.confirmed_input = True
                # Keep only the confirmed player's side in this session. A
                # rejected draft must never reappear as heard dialogue.
                self.working.add(req, plan.model_copy(update={"speech_before": ""}), decision)
            if opening:
                if core.mode != "NoMemory":
                    self.working.add(req, plan, decision)
            elif not trace["error"] and decision.embodied and not trace.get("isolated"):
                plan.movement = trace.get("movement", "stay")
                plan.initiative = trace.get("presented", "speak")
                if trace.get("receipt_only") or trace.get("presented") in ("wait", "watch"):
                    plan.speech_before = ""
                if trace.get("look"):
                    plan.gaze.kind, plan.gaze.target_id = "object", trace["look"]
                if core.mode != "NoMemory" and not trace.get("initiative_pause"):
                    self.working.add(req, plan, decision)
            changes = {k: round(v - before.relationship[k], 5) for k, v in state.relationship.items()}
            trace.update(provider=label, operation=op, strategy=expression.strategy, state_update_ms=elapsed(updating),
                         relationship_delta=changes, story_event=decision.event, constraint=decision.reason,
                         retrieved=[m.id for m in candidates], candidates=[], elapsed_ms=elapsed(started))
            trace["summary"] = (f"{label} / {decision.event or '-'} / {op} / {expression.strategy}"
                                f" / {len(plan.memory_refs)} refs / {trace['elapsed_ms']} ms")
            if staged:
                self._settle_input(db, req, confirmed, decision, trace)
            playback = None
            if core.preview and not opening and not trace["error"] and not trace.get("receipt_only"):
                from .live import preview_plan
                playback = preview_plan(core.preview, decision.preview, plan, episodes=use_episodes, trace=trace)
            core.finish(db, req, plan, trace)
            if (not trace["error"] and not decision.embodied and req.input.source in ("text", "asr")
                    and decision.reason not in ("review_declined", "unreliable_input")):
                self.remember(req, plan, decision)
        if playback is not None:
            core.preview.commit(decision.preview, playback)
        return plan
