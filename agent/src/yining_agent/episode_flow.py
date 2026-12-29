"""Orchestration for live play. Validated input survives an unusable performance."""
import asyncio
import json
from dataclasses import dataclass
from datetime import datetime
from time import perf_counter

import httpx
from pydantic import ValidationError

from . import acting, adjudication, agenda, dates, episodes, interpret, live, perspective, resolution, semantic, working
from . import answer_parts, life_history, occurrence_review, oral, reactions, reading_recovery, recall, version_review
from .adjudication import InputAudit, SpeechAudit
from .contracts import CATALOG, Proposal, TurnRequest
from .dialogue import check_pending, elapsed
from .memory.context import Directory, directory
from .memory.continuations import (REPORT_SCOPE, confirm_report, corroborate, extend_report,
                                   pending_report, reconcile_reports, report_properties)
from .memory.subjects import OWNER_SCOPE
from .memory.proofs import keep_confirmed, needs_sentence_proof, outside_event, source_units, split_claims
from .planning import validate
from .providers import ChatProvider, layers
from .model_request import RequestBudget, request
from .review_contracts import QUESTION_FORMAT, SOURCE_FORMAT, QuestionWire, SourceWire
from .structured_output import live_format
from .review_stream import ReviewStream, finish
from .story import ACTIVE, norm
from . import answer_plan, event_scope, input_wire, lookup_review, model_request, source_scope, speech_scope
from .stream_audit import DraftAudit
from .turn_proposal import (PASSIVE, BoundTurn, Delivery, JointStream, PassiveCheck,
                            delivery, joint_view, passive_authority, passive_candidate, passive_read)


def turn_budget(provider):
    return min(18., provider.budget)


@dataclass
class Confirmed:
    decision: semantic.Decision | None = None
    evidence: tuple = ()


def snapshot(dialogue, req, trace):
    core = dialogue.core
    blind = core.mode == "NoMemory"
    consent = core.provider.notes and not blind
    text = req.input.text.strip() if req.input.source in ("text", "asr") else ""
    if text and (not acting.safe_text(text) or (req.input.confidence is not None and req.input.confidence < .7)):
        raise ValueError("unreliable_input")
    with core.store.transaction() as db:
        check_pending(db, req)
        now = core.store.now()
        rows = [] if blind else core.store.context(db, req.profile_id)
        current = [m for m in rows if m.status in ("active", "unconfirmed")]
        state = core.psy.updater.initial(now) if blind else core.psy.state(db, req.profile_id)
        scene = semantic.scene(req, current, now)
        profile = dates.identity(db, req.profile_id)
        query = text + " " + scene.get("pointing", "") if scene.get("pointing") else text
        book = directory(db, req.profile_id, rows, query, req.date_number, consent, now)
        if consent and text:
            book.event_history = event_scope.snapshot(db, req, book)
        expiry = None if blind else core.store.last_expiry(db, req.profile_id)
        previous, avoid = working.phrasing(db, req, expiry) if consent else ([], [])
        history, immediate = ((dict(recent=[], earlier=[]), None) if blind
                              else dialogue.working.view(req, expiry=expiry))
        if consent and req.input.source == "ambient" and not req.world.senses.handed:
            history["prior_initiative"] = working.prior_initiative(db, req, book, expiry)
    scene["senses"] = req.world.senses.model_dump()
    if req.world.senses.handed:
        handoff = semantic.room_topic(req, now)
        if handoff:
            scene["handoff"] = dict(giver="玩家", receiver="以寧", item=handoff[1], observed=handoff[2])
            story = ACTIVE.get()[3].objects.get(handoff[1])
            if story:
                scene["handoff"]["canon"] = story[0]
    scene["comic"] = dict(edition=dates.edition(current, req.date_number),
                          pages=list(ACTIVE.get()[0].staging.pages))
    arc, _ = working.relationship_arc(current, req.date_number, consent)
    impressions = [m.perspective for m in current if m.perspective and m.perspective.feeling]
    continuity = dict(arc=arc, intentions=working.intentions(current, immediate, consent),
                      opportunities=agenda.project(book.goals, req.date_number, scene["objects"]),
                      affinity=round(state.affinity, 3), persistence=round(state.persistence, 3),
                      recent_changes=[dict(day=p.date, feeling=p.feeling.model_dump()) for p in impressions[:3]])
    if req.input.source == "ambient" and not req.world.senses.handed:
        continuity["attention"] = agenda.attention(book)
        continuity["feedback"] = history.get("feedback", {})
        continuity["next_step"] = agenda.next_step(book, state, continuity, history, consent)
        trace["initiative_cues"] = {kind: len(keys) for kind, keys in continuity["attention"].items()}
    packet = dict(scene=scene, player_profile=profile, state=layers(state), continuity=continuity, evidence=book.evidence,
                  recent=history["recent"], earlier=history["earlier"], player=text, notes=consent,
                  delivery=history.get("delivery", []))
    trace.update(window=len(history["recent"]), pool_size=len(book.handles), embodied=True,
                 retriever="episode_directory", agenda_size=len(book.goals), notes=consent)
    return book, packet, previous, avoid, now


RECOVERY_ERRORS = (ValueError, OSError, httpx.HTTPError, asyncio.TimeoutError)


async def read_input(model, packet, trace, review):
    started = perf_counter()
    window = RequestBudget(model)
    system = episodes.OBSERVE
    if isinstance(review, JointStream):
        system = (oral.SYSTEM if review.opening else episodes.JOINT) + reactions.instruction()
    try:
        for attempt in range(2):
            field = "structure"
            try:
                raw = await request(model, system, packet, 900, review,
                                    retry_trace=trace if not attempt else None, stage="interpretation", window=window)
                if packet.get("source") == "ambient":
                    # A Unity observation has no conversational speaker. The
                    # transport owns that label, including during affect repair.
                    # ReviewStream rechecks any projection that changed here.
                    observation = json.loads(raw)
                    if isinstance(observation, dict):
                        observation["who"] = "sensor"
                        raw = json.dumps(observation, ensure_ascii=False)
                return episodes.decode(raw, trace)
            except ValidationError as exc:
                loc = exc.errors(include_input=False, include_context=False, include_url=False)[0]["loc"]
                if loc and loc[0] in episodes.Reading.model_fields:
                    field = loc[0]
                if field == "facts" and not attempt and window.available and isinstance(review, JointStream):
                    # Do not replace a valid performance or re-roll an event
                    # because its list of ordinary facts was omitted. Consume
                    # the same retry budget, then run the normal input audit.
                    try:
                        draft = reading_recovery.without_missing_list(raw)
                    except ValueError:
                        pass
                    else:
                        facts_view = dict(packet, source_units=source_units(packet["player"]))
                        patch = await request(model, episodes.READ + reading_recovery.FACTS_ONLY,
                                              facts_view, 430, stage="fact_repair", window=window)
                        try:
                            restored = reading_recovery.restore_list(draft, patch)
                        except ValueError:
                            trace["reading_failed_field"] = field
                            raise ValueError("invalid_reading") from None
                        trace["fact_list_recovered"] = True
                        return restored
                if field in episodes.AFFECT_KEYS:
                    # Only a separately valid observation can survive a missing
                    # appraisal. It still goes through normal independent review.
                    try:
                        observed = episodes.decode(raw, {}, without_affect=True)
                    except ValueError:
                        pass
                    else:
                        trace["affect_retry_field"] = field
                        try:
                            replacement = await asyncio.wait_for(
                                request(model, reading_recovery.reassess(field), packet, 300, stage="affect_repair"), 4)
                            result = reading_recovery.merge_affect(raw, replacement, trace)
                            trace["affect_recovered"] = True
                            return result
                        except RECOVERY_ERRORS:
                            trace["affect_unavailable"] = True
                            return observed
            except ValueError:
                pass
            if attempt or not window.available or reactions.published():
                trace["reading_failed_field"] = field
                raise ValueError("invalid_reading") from None
            await review.discard_partial()
            trace["reading_retry_field"] = field
            system += f"\n從原文重新獨立解讀，留意 {field} 的格式，所有欄位都要有。"
    finally:
        trace["interpret_ms"] = elapsed(started)


async def perform(provider, packet, trace, review):
    start = perf_counter()
    view = perspective.actor(packet)
    system = episodes.REACTION if packet.get("current_facts") else episodes.SPEAK
    if packet.get("objective", {}).get("present_only"):
        system = episodes.SOCIAL
        trace["social_projection"] = True
    if perspective.contact(packet["scene"]):
        system = episodes.CONTACT
    elif packet["scene"]["source"] == "ambient":
        system = episodes.INITIATIVE
        view["initiative"] = packet["initiative"]
    # A revised performance has a fixed contract. Missing operation fields
    # must never be guessed locally, including after a successful write.
    if live_format(getattr(provider, "live_format", None)) == "json_schema":
        system += "\n本次台詞按固定格式填寫，口頭回答 move=speak。無任務 task 填空字串，無引用 refs、history 填空陣列，原地不動 movement=stay。"
    raw = await request(provider, system, view, 360, review,
                        retry_trace=trace if not trace.get("repairs") else None, stage="response",
                        schema=Delivery)
    trace["response_ms"] = elapsed(start)
    result = json.loads(raw)
    if isinstance(result, dict):
        # Normalize only an unambiguous handle, discard any generated quotation.
        if isinstance(result.get("refs"), list):
            result["refs"] = [next(iter(x)) if isinstance(x, dict) and len(x) == 1 else x
                              for x in result["refs"]]
    try:
        delivery = interpret.performance(Delivery, result)
        if system == episodes.INITIATIVE and delivery.task:
            plan = packet["initiative"]["plan"]
            if plan.get("progress") != "pursue" or plan.get("task") != delivery.task:
                # A performance cannot grant itself an opportunity or close a different task.
                trace["plan_check"] = "unapproved_task"
                delivery = delivery.model_copy(update={"task": ""})
        return delivery
    except ValidationError as problem:
        # A response may fail structural validation before the speech reviewer
        # runs. Record field names, never the raw utterance or provider payload.
        trace["delivery_fields"] = sorted({str(error["loc"][0]) for error in problem.errors(
            include_input=False, include_context=False, include_url=False)
            if error["loc"] and error["loc"][0] in Delivery.model_fields})
        raise


def checked_references(p, read, book, packet, scope):
    eligible = book.eligible(read.period, read.day)
    if not p:
        return "missing"
    if not set(p.refs) <= eligible.keys() or len(p.refs) > 6:
        return "time"
    if scope.blocked.intersection(p.refs):
        return "owner"
    if p.task and p.task not in book.goals:
        return "unsupported"
    if p.move not in ("watch", "wait") and (not p.speech.strip() or len(p.speech) > 135
                                            or not acting.safe_text(p.speech)):
        return "unsupported"
    if packet["player"] and p.move != "speak":
        return "ooc"
    if p.move == "offer" and packet["scene"]["source"] != "ambient":
        return "ooc"
    if p.move in ("watch", "wait") and (p.speech or p.refs):
        return "unsupported"
    return ""


def ready_for_voice(core, line, read, previous=None):
    if not line or not line.speech or read.appraisal is None or not core.preview or not acting.safe_text(line.speech):
        return None
    reserve = min(1., max(0., read.appraisal[-1] / 9))
    direction = acting.direction_for_reserve(line, reserve)
    # An already scheduled full performance outranks a speculative prefix.
    # The final playback check compares style and text again at commit.
    from .preview import SpeechPreview
    if SpeechPreview.reusable(previous, line.speech, direction):
        return previous
    return core.preview.start(live.prefix(line.speech), direction, reuse=previous)


class VoiceOverlap:
    """Speculate locally on closed fields. Preview.commit compares the final text and audio style."""
    def __init__(self, core, trace):
        self.core = core
        self.trace = trace
        self.started = perf_counter()
        self.reset()

    def reset(self):
        self.line = self.read = self.ticket = None

    def observe_reading(self, data):
        values = data.get("appraisal")
        if isinstance(values, dict):
            values = [values.get(k) for k in episodes.AppraisalFields._fields]
        if not isinstance(values, list) or len(values) != 8 or type(values[-1]) is not int:
            return False
        from types import SimpleNamespace
        self.read = SimpleNamespace(appraisal=values)
        self._try_start()
        return True

    def observe_voice(self, data):
        keys = ("speech", "tone", "strength", "move")
        if not all(k in data for k in keys):
            return False
        try:
            # Only speech, strength and tone affect local synthesis. No guessed
            # metadata enters the validated performance or the persisted plan.
            self.line = Delivery(**{k: data[k] for k in keys}, refs=[], gaze="player",
                                 gesture="none", face="neutral")
        except ValidationError:
            return False
        self._try_start()
        return True

    def _try_start(self):
        if self.read and self.line and not self.ticket and len(self.line.speech) <= 135:
            self.ticket = ready_for_voice(self.core, self.line, self.read)
            if self.ticket:
                self.trace["preview_start_ms"] = elapsed(self.started)


def commit_performance(req, packet, book, decision, line, ticket, trace):
    """Only an approved utterance or observed action can progress a plan."""
    if line.move == "wait":
        decision.action = None
        line = line.model_copy(update={"movement": "stay"})
    chosen = [book.handles[h] for h in dict.fromkeys(line.refs)]
    if decision.mind and decision.mind.progress == "pursue":
        goal = book.goals.get(line.task)
        if not goal or goal.source != decision.mind.task_ref or (not decision.action and not line.speech):
            decision.mind = decision.mind.model_copy(update=dict(progress="none", task_ref=""))
        elif goal.execution:
            action = decision.action
            if not action or goal.execution != f"{action.type}@{action.target_id}":
                decision.mind = decision.mind.model_copy(update=dict(progress="defer"))
                trace["plan_check"] = "waiting_for_execution"
    trace.update(movement=line.movement, initiative=req.input.source == "ambient", presented=line.move)
    if line.gaze in {o["id"] for o in packet["scene"]["objects"]} | {"comic"}:
        trace["look"] = line.gaze
    elif line.movement == "approach":
        trace["movement"] = "stay"
    decision.direction = acting.direct(line, decision.mind)
    decision.preview = ticket
    if ticket:
        trace["preview_ready_at_approval"] = ticket[1].done()
    decision.links = tuple(m.id for m in chosen)
    plan = Proposal(speech_before=line.speech or "…", memory_refs=list(decision.links),
                    actions=[decision.action] if decision.action else [])
    validate(req, plan, chosen)
    return plan, decision, chosen


def input_only(decision):
    """Retain approved input, never a failed draft, requested actuator or delivery."""
    from dataclasses import replace
    mind = decision.mind
    if mind and mind.progress == "pursue":
        mind = mind.model_copy(update={"progress": "defer"})
    return replace(decision, mind=mind, direction=None, links=(), preview=None, action=None)


def receipt_performance(req, decision, trace, choice=None):
    """Discard speculative speech. Only the executor can describe the outcome."""
    safe = input_only(decision)
    chosen = [choice.evidence] if choice else []
    safe.links = tuple(record.id for record in chosen)
    safe.action = choice.action if choice else decision.action
    trace.update(receipt_only=True, presented="speak", movement="stay")
    plan = Proposal(speech_before="…", actions=[safe.action], memory_refs=list(safe.links))
    return validate(req, plan, chosen), safe, chosen


async def audit(judge, message, view, schema, trace, timer):
    started = perf_counter()
    system = episodes.BOUNDARY + message
    critical = issubclass(schema, (InputAudit, SpeechAudit))
    # Source recovery already has a separate, less privileged question-only pass.
    # Do not multiply that fallback by transport and schema retries.
    source_check = schema in (source_scope.SourceScope, source_scope.QuestionScope)
    wire = None
    if source_check and live_format(getattr(judge, "live_format", None)) == "json_schema":
        wire = SourceWire if schema is source_scope.SourceScope else QuestionWire
        system += SOURCE_FORMAT if wire is SourceWire else QUESTION_FORMAT
    elif issubclass(schema, InputAudit) and live_format(getattr(judge, "live_format", None)) == "json_schema":
        wire = input_wire.wire_for(schema, view)
        if wire:
            system += input_wire.INPUT_FORMAT
    output = wire or (schema if schema in (adjudication.Alternatives, adjudication.Admission) else None)
    window = RequestBudget(judge, attempts=1 if source_check else 2)
    try:
        for attempt in range(2):
            try:
                projected = None
                raw = await request(judge, system, view, 420,
                                    retry_trace=trace if critical and not attempt else None,
                                    stage=timer.removesuffix("_ms"), window=window,
                                    schema=output)
                if wire:
                    projected = wire.model_validate_json(raw).project()
                    return schema.model_validate(projected, context=view)
                return schema.model_validate_json(raw, context=view)
            except ValueError as exc:
                # Report only known schema fields and validation categories,
                # never values, unrecognised keys, message text or response data.
                problems = exc.errors(include_input=False, include_context=False,
                                      include_url=False) if isinstance(exc, ValidationError) else []
                if schema is source_scope.SourceScope and problems:
                    # A malformed permission or ownership label cannot
                    # authorize anything. Preserve independently grounded
                    # questions instead of reading the identical text again.
                    try:
                        payload = projected if wire else json.loads(raw)
                    except ValueError:
                        payload = None
                    if (isinstance(payload, dict) and payload.get("questions") and "question" in payload
                            and not payload.get("disclosures") and not payload.get("premise")
                            and payload.get("presentation") == "unspecified"):
                        try:
                            question_scope = source_scope.QuestionScope.model_validate(
                                {k: payload[k] for k in ("question", "questions", "event_domain", "event_window")
                                 if k in payload}, context=view)
                        except ValidationError:
                            pass
                        else:
                            trace.update(source_unavailable=True, source_recovered=True)
                            return source_scope.SourceScope.voice_only(question_scope)
                faults = trace.setdefault("audit_faults", [])
                for problem in problems[:3]:
                    loc = problem["loc"]
                    field = loc[0] if loc and loc[0] in schema.model_fields else "_"
                    faults.append(dict(schema=schema.__name__, field=field, kind=problem["type"]))
                trace["invalid_judgment"] = True
                if source_check or attempt or not window.available:
                    raise ValueError("invalid_judgment") from None
                # Never echo model output or user text into system instructions.
                fields = set()
                if isinstance(exc, ValidationError):
                    fields = {err["loc"][0] for err in exc.errors(include_input=False, include_context=False)
                              if err["loc"] and err["loc"][0] in schema.model_fields}
                hint = ", ".join(sorted(fields)) or "JSON"
                if issubclass(schema, SpeechAudit):
                    hint += "。必填 life 和 answers 字串陣列、roles、grounded、speech、request。無引用填 []，其他空欄省略"
                system += f"\n請重新獨立核對。修正 {hint} 的格式與型別，只填允許的代號。"
    finally:
        trace[timer] = trace.get(timer, 0) + elapsed(started)
        trace["verify_ms"] = sum(trace.get(key, 0) for key in (
            "social_review_ms", "input_review_ms", "speech_review_ms", "relation_review_ms",
            "stance_review_ms", "intent_review_ms", "feeling_review_ms", "present_review_ms", "life_review_ms",
            "life_draft_ms", "parent_review_ms", "binding_review_ms", "clause_review_ms"))


def input_check(judge, packet, trace, overlap=None):
    def check(candidate):
        instruction = adjudication.INPUT
        schema = InputAudit
        view = perspective.input_review(packet, candidate)
        primary = (trace.get("input_staged") and reactions.enabled() and not packet.get("verify_sentence")
                   and not packet.get("verify_split") and not packet.get("citation_errors"))
        if primary and version_review.eligible(candidate, packet):
            schema = version_review.ChangeAudit
            instruction = version_review.PROMPT
            view["source_units"] = {}
        elif primary and occurrence_review.coordinates(view):
            schema = occurrence_review.OccurrenceAudit
            instruction = occurrence_review.PROMPT
        if "feedback" in packet["continuity"]:
            instruction += episodes.CONVERSATION_SPACE
            view["dialogue"] = perspective.dialogue(packet["recent"])
            view["last_contact"] = packet["continuity"].get("next_step", {}).get("last_contact", {})
        if packet.get("verify_sentence"):
            # An individual clause cannot establish both antecedent and
            # predicate. In this fresh review the only citable unit is player.
            view["source_units"] = {}
            instruction += ("\n本次只核對一項跨子句資料。獨立檢查原句是否只有一位持有者、前後句是否共用主詞，"
                            "原句必須直接支持歸屬、屬性和值。不同人的內容、引語、歧義、否定或推測不可核准。"
                            "若核准資料，填 approved=[0]、whole_source=true，subjects 的 0 填原文主人。"
                            "禁止填 citations 或 spans。若不確定填 approved=[]。其餘欄位仍須獨立核對。")
        elif packet.get("verify_split"):
            instruction += ("\n獨立核對同一人的多項資料。若相鄰分句省略同一主人且屬性確屬此人，"
                            "citations 填值分句，antecedents 填主人分句，subjects 填主人原文。"
                            "玩家直接陳述本人資料才列入 direct。替別人做的事或歧義一律不收。")
        elif packet.get("citation_errors"):
            instruction += "\n上回的證據範圍無法定位。重新獨立判定；只有原文同時支持歸屬、值和屬性時才核准，核准時優先選 source_units 裡的完整子句編號，禁止截去值。"
        if candidate.get("facts"):
            instruction += OWNER_SCOPE
        return audit(judge, instruction, view, schema, trace, "input_review_ms")
    return ReviewStream(perspective.INPUT_FIELDS, check, aliases={"new_facts": "facts"},
                        observe=overlap.observe_reading if overlap else None)


def review_reply(judge, view, questions, trace, *, passive=False, opening=False):
    instruction = adjudication.SPEECH
    # A comparison must be authorized by the independent judge. The actor's
    # chosen period and references are deliberately not supplied as a hint.
    has_versions = any(row.get("status") == "superseded" for row in view.get("evidence", {}).values())
    # Only search what remains after the question-specific source restrictions.
    if candidates := life_history.source_index(view):
        view = dict(view, source_candidates=candidates)
    if "initiative_review" in view:
        instruction += episodes.INITIATIVE_REVIEW
    view = answer_parts.review_view(questions, view)
    if questions:
        instruction += answer_parts.REVIEW
        if all(kind == "feeling" for kind, _ in questions):
            instruction += answer_parts.CURRENT_STATE
    if view.get("check_voices"):
        instruction += answer_parts.SPEAKERS
    if passive:
        instruction += PASSIVE
    if has_versions:
        instruction += adjudication.VERSION_REVIEW
    schema = PassiveCheck if passive else SpeechAudit
    if opening:
        instruction += oral.REVIEW
        schema = oral.Audit
    def standard():
        return audit(judge, instruction, view, schema, trace, "speech_review_ms")

    if not passive and lookup_review.eligible(judge, view, questions):
        return lookup_review.check(judge, view, trace, standard)
    return standard()


async def reviewed_line(core, judge, base, trace, reading, previous=None, overlap=None, *, scope=None):
    def check(candidate):
        view = perspective.review_sources(perspective.speech_review(base, candidate), scope)
        continuity = base["continuity"]
        if "feedback" in continuity:
            plan = base["initiative"]["plan"]
            task = plan.get("task") if plan.get("progress") == "pursue" else None
            view["initiative_review"] = dict(feedback=continuity["feedback"],
                                             contact=continuity.get("next_step", {}).get("last_contact", {}),
                                             invitation=base["initiative"].get("invitation", "unspecified"),
                                             task=continuity["opportunities"].get(task))
        return review_reply(judge, view, base.get("questions"), trace)

    observer = overlap.observe_voice if overlap else None
    async with ReviewStream(perspective.SPEECH_FIELDS, check, observe=observer) as review:
        line = await perform(core.provider, base, trace, review)
        # The actor and its critic do not depend on the analyst. A bad
        # observation must never imply that an otherwise valid line is safe,
        # but need not destroy the independently completed performance.
        ticket = None
        if core.preview and reading.done() and not reading.cancelled() and reading.exception() is None:
            ticket = ready_for_voice(core, line, reading.result(), overlap.ticket if overlap else previous)
        elif overlap:
            ticket = overlap.ticket
        return line, await review.resolve(line), ticket


def retain(confirmed, book, decision):
    confirmed.decision = input_only(decision)
    confirmed.evidence = tuple(book.handles.values())


async def recover_parent(judge, text, evidence, read, verdict, trace):
    """Two blind readings can recover an omitted link, never replace conflicting links."""
    status = {"apology": "unresolved", "fulfillment": "open"}.get(read.event)
    if not status or (read.link and verdict.parent) or not verdict.confirms(read, text):
        return read, verdict
    pending = {k: v for k, v in evidence.items() if v.get("status") == status and v.get("source")}
    if not pending:
        return read, verdict
    view = dict(player=text, pending=pending)
    trace["parent_recovery"] = "unconfirmed"
    try:
        vote, proof = await asyncio.wait_for(asyncio.gather(
            audit(judge, adjudication.RELATION, view, adjudication.Observation, trace, "relation_review_ms"),
            audit(judge, adjudication.PARENT_EVIDENCE, view, adjudication.ParentEvidence, trace, "parent_review_ms"),
            return_exceptions=True), timeout=3.)
    except asyncio.TimeoutError:
        trace["parent_recovery"] = "timeout"
        return read, verdict
    if (isinstance(vote, adjudication.Observation) and isinstance(proof, adjudication.ParentEvidence)
            and vote.confirms(read, text) and proof.confirms(text, pending, vote)
            and all(not ref or ref == vote.parent for ref in (read.link, verdict.parent))):
        trace["parent_recovery"] = "verified"
        return read.model_copy(update=dict(link=vote.parent)), verdict.model_copy(update=dict(parent=vote.parent))
    return read, verdict


async def reconcile(judge, reader, read, verdict, trace):
    text = reader["player"]
    extra = adjudication.needs_event_review(read, verdict, text)
    corroborated = False
    prior = adjudication.prior_incidents(read, verdict, reader["evidence"]) if read.who == "self" else {}
    other = None
    if extra or prior or adjudication.disputed(read, verdict, text):
        pending = {k: v for k, v in reader["evidence"].items() if v.get("status") in ("open", "unresolved")}
        view = dict(player=reader["player"], pending=pending)
        try:
            instruction = adjudication.RELATION
            if prior:
                instruction += adjudication.OCCURRENCE
                view["prior"] = prior
            if extra:
                instruction += "\n只在整句明確無歧義時確認。quote 必須逐字複製完整 player，包含所有限定和標點。"
            other = await audit(judge, instruction, view, adjudication.Observation,
                                trace, "relation_review_ms")
            corroborated = (extra and other.confirms(read, text) and other.quote == text
                            and verdict.parent == read.link == other.parent)
            read, verdict = adjudication.consensus(read, verdict, other, text)
            if extra:
                trace["event_corroborated"] = corroborated
        except (ValueError, OSError, httpx.HTTPError, asyncio.TimeoutError):
            trace["relation_inconclusive"] = True
    if prior and any(row["event"] == read.event for row in prior.values()):
        # Confirming an event type alone cannot distinguish a new occurrence
        # from mentioning a previous one. Require new grounded evidence.
        fresh = bool(other and other.confirms(read, text) and adjudication.new_incident(other, text, prior))
        trace["distinct_incident"] = fresh
        if not fresh:
            verdict = verdict.model_copy(update=dict(event="none", parent="", mind=False, threat_review=None))
            corroborated = False
    read, verdict = await recover_parent(judge, text, reader["evidence"], read, verdict, trace)
    return read, verdict, corroborated


def _missing_occurrence_vote(result, read, source, units):
    """A positive, grounded pair still needs a second independent vote."""
    return (result.occurrence == "player_report" and result.approved == result.direct == [0, 1]
            and list(units) == [result.lead, result.detail] and result.event == read.event == "none"
            and read.who == "self" and not read.recall and read.action == "none"
            and len(read.facts) == 2 and all(f.operation == "add" and not f.previous and f.subject == "我"
                                             and f.domain == "experience" for f in read.facts)
            and source is not None and source.owner in ("unclear", "player")
            and source.presentation == "unspecified" and source.question == "other"
            and not (source.questions or source.premise or source.continuations or source._report)
            and source.owner_words in ("", "我") and all(s == "我" for s in source.subjects)
            and all(s in units.values() for s in source.disclosures))


@dataclass(frozen=True)
class InputLane:
    model: ChatProvider
    judge: ChatProvider
    reader: dict
    book: Directory
    req: TurnRequest
    notes: bool
    now: datetime

    def authorize(self, read, verdict, trace, *, corroborated=False, event_quote=""):
        return episodes.authorize(self.req, read, verdict, self.book, trace, self.notes, self.now,
                                  event_corroborated=corroborated, event_quote=event_quote)

    async def review_claims(self, read, review, trace, source, deadline, override=None):
        text = self.reader["player"]
        pending = split_claims(read.facts, text) if self.notes and not read.recall else {}
        units = source_units(text)
        report = pending_report(source, read, units, text) if self.notes and not override else None
        proof = None
        if report:
            # Recheck the original literals in parallel. Neither earlier
            # owner votes nor the proposed dependency are sent to the judge.
            properties = report_properties(report, read.facts)
            proof = asyncio.create_task(audit(
                self.judge, adjudication.FACT_BINDINGS + REPORT_SCOPE,
                dict(player=text, source_units=units, properties=properties),
                adjudication.OccurrenceBinding, trace, "binding_review_ms"))
        elif pending and source and source.disclosures and read.who in ("self", "other"):
            # This blind vote cannot see the proposed owners. Run it beside
            # the normal review, only for a genuinely split assertion.
            proof = asyncio.create_task(audit(
                self.judge, adjudication.CLAUSE_OWNERS,
                dict(player=text, source_units=units, properties={
                    key: dict(attribute=read.facts[int(key)].attribute, value=value)
                    for key, value in pending.items()}),
                adjudication.ClauseOwners, trace, "clause_review_ms"))
        try:
            verdict = override or await review.resolve(read)
            if proof and (report or any(int(k) in verdict.approved and k not in verdict.antecedents for k in pending)):
                try:
                    result = await asyncio.wait_for(proof, timeout=min(1.5, max(0., deadline - perf_counter())))
                    if report:
                        verdict = confirm_report(report, verdict, result, read.facts, units, text)
                        trace["report_binding"] = "confirmed" if verdict._report else "rejected"
                    else:
                        verdict = result.corroborate(verdict, read.facts, pending, text)
                except RECOVERY_ERRORS:
                    if report:
                        trace["report_binding"] = "unavailable"
                    else:
                        trace["clause_review_unavailable"] = True
        finally:
            if proof:
                await finish(proof)
        if verdict.antecedents:
            trace["antecedent_count"] = len(verdict.antecedents)
        if "feedback" in self.reader["continuity"]:
            trace["invitation"] = episodes.conversation_space(verdict, self.reader["recent"])
        # A blind binding vote has already resolved (or vetoed) the entire
        # pair. Do not replace its evidence with the initial split spans.
        result = verdict if report else corroborate(verdict, source)
        if isinstance(result, occurrence_review.OccurrenceAudit):
            if not result._report or not result.approved:
                if (not report and not trace.get("rejected_units")
                        and _missing_occurrence_vote(result, read, source, units)):
                    trace.update(report_binding="unavailable", occurrence_gap=True,
                                 incomplete_bindings=list(units))
                else:
                    trace["report_binding"] = "rejected"
                return result.model_copy(update={"approved": [], "direct": []})
            trace["report_binding"] = "confirmed"
        return result

    async def understand(self, read, review, trace, confirmed, deadline, override=None, source=None):
        # The independent source reader knows about omissions before the
        # authority vote completes. Overlap only extraction, never a decision.
        gap = self.missing(source, read)
        retryable = bool(self.notes and self.reader["player"] and not trace.get("reading_retry_field")
                         and not trace.get("fact_list_recovered"))
        supplement = None
        if (trace.get("input_staged") and reactions.enabled() and not read.recall
                and read.action == "none" and all(f.operation == "add" and not f.previous
                and f.domain != "proposal" for f in read.facts)):
            # A missing addition cannot authorize a reaction or overwrite a
            # version. The durable worker may recover it after this turn.
            retryable = False
        # Wait for the version decision before speculating about a gap on
        # that timeline. Only a rejected change can require a second reading.
        revision = trace.get("input_staged") and reactions.enabled() and any(f.previous for f in read.facts)
        if (gap and retryable and not revision and read.event == "none" and deadline - perf_counter() >= 1.5
                and not pending_report(source, read, source_units(self.reader["player"]), self.reader["player"])):
            packet = dict(self.reader, recent=[], source_units=source_units(self.reader["player"]),
                          review_clauses=source.disclosures)
            supplement = asyncio.create_task(request(self.model, episodes.READ + reading_recovery.FACTS_ONLY,
                                                     packet, 430, stage="fact_repair"))
        try:
            verdict = await self.review_claims(read, review, trace, source, deadline, override)
            return await self.verify(read, verdict, trace, confirmed, deadline, source,
                                     override is not None, retryable, supplement)
        finally:
            if supplement:
                await finish(supplement)

    def missing(self, source, read):
        return bool(source and source.missing(read.facts) and not read.recall
                    and read.who in ("self", "other") and not semantic.AMBIGUOUS.search(self.reader["player"]))

    async def verify(self, read, verdict, trace, confirmed, deadline, source, passive, retryable, supplement):
        # Independent raw-input authority can narrow a request, never grant one.
        if source and source.presentation == "voice":
            verdict = verdict.model_copy(update=dict(action=False, preference_request="decline"))
        proposed = (read.event, read.link)
        read, verdict, corroborated = await reconcile(self.judge, self.reader, read, verdict, trace)
        changed = proposed != (read.event, read.link)
        if changed:
            trace["assessment"] = "reclassified"
            # The first vote never saw an appraisal of the corrected event.
            verdict = verdict.model_copy(update=dict(mind=False, threat_review=None))
        trace["event_confidence"] = read.confidence
        # An explicit refusal applies even to a named, present-tense prop.
        # Veto before authorization, including the receipt-only path.
        if read.action in ("look_at", "point_at", "recommend"):
            veto = verdict.preference_request == "decline"
            unrelated = (verdict.preference_request in ("character", "recall")
                         and (read.action == "recommend" or read.recall))
            if veto or unrelated:
                verdict = verdict.model_copy(update={"action": False})
        trace["requested_action"] = read.action
        trace["action_authorized"] = verdict.action
        trace["preference_request"] = verdict.preference_request
        if resolution.revision_only(read, verdict, source):
            read = read.model_copy(update={"recall": False, "select": [], "period": "current", "day": 0})
            trace["revision_context"] = True
        decision = self.authorize(read, verdict, trace, corroborated=corroborated)
        from . import deferred
        if not trace.get("occurrence_gap"):
            deferred.remember_veto(trace, self.reader["player"], read, verdict)
        if passive:
            # Authoritative capability boundary. Even a name shared with a
            # prop cannot create an observation on this read-only path.
            decision = semantic.Decision(embodied=True, episode=True, mind=decision.mind)
        retain(confirmed, self.book, decision)
        # Establish the authority of this event and any other input first.
        # A cancelled or failed optional assessment must not erase the event.
        rejected = trace.get("affect_status") in ("review_rejected", "invalid_perspective", "missing_fields")
        if decision.event in adjudication.SIGNIFICANT and (changed or rejected):
            trace["affect_retry_reason"] = "reclassified" if changed else trace["affect_status"]
            read = await self.reappraise(read, decision, verdict, trace, deadline, corroborated)
            retain(confirmed, self.book, decision)
        gaps = ("unbound", "ambiguous", "unconfirmed")
        # The overall confidence covers the entire interpretation, including
        # ambiguous details. A fact-only read has its own confidence and a new
        # independent owner/citation check. Never relax the original threshold.
        uncertain_facts = ("confidence" in trace["claims"] and read.confidence < .88
                           and read.who in ("self", "other") and self.req.input.source in ("text", "asr")
                           and not read.recall and not semantic.AMBIGUOUS.search(self.reader["player"]))
        event_quote = ""
        if decision.event in adjudication.SIGNIFICANT:
            event_quote = verdict.quote or self.reader["player"]
            if source:
                remaining = [part for part in source.disclosures if outside_event(part, event_quote)]
                source = source.model_copy(update={"disclosures": remaining})
        missing = self.missing(source, read)
        if isinstance(verdict, version_review.ChangeAudit):
            # A named refusal cannot be overridden by a second extraction.
            # Only complete coverage and a successful version write close a gap.
            trace["version_review"] = bool(decision.accepted)
            retryable = False
            if decision.accepted and verdict.whole_source and verdict.coverage:
                missing = False
        if missing and len(decision.accepted) == 1 and len(source.disclosures) == 2:
            # Coverage is measured against what survived authorization, not
            # just the extractor's topic, which may itself span a boundary.
            excerpt = decision.accepted[0].excerpt
            if excerpt and all(part in excerpt for part in source.disclosures):
                missing = False
        if missing:
            trace["source_gap"] = True
        omitted = verdict.has_omission(self.reader["player"]) and outside_event(verdict.omission, event_quote)
        incomplete = (missing or uncertain_facts or omitted or trace.get("invalid_claims")
                      or any(s in gaps for s in trace["claims"]))
        if incomplete and trace.get("report_binding") in ("rejected", "unavailable"):
            # A supplementary extraction cannot override a veto or invent
            # a missing vote for either half of the same occurrence.
            trace.update(coverage_failure="report_unconfirmed", incomplete_input=True)
            return read, decision
        if (missing and not omitted and trace.get("input_staged") and reactions.enabled()
                and read.facts and len(decision.accepted) == len(read.facts)
                and all(f.previous and f.operation in ("update", "correct") for f in decision.accepted)):
            # The already reviewed replacement is final. Any additional
            # independent detail can only be admitted as a new assertion.
            retryable = False
        if trace.get("input_staged") and incomplete and not retryable:
            trace.update(input_deferred=True, incomplete_input=True)
        if retryable and incomplete:
            # Reserve the end of the turn for the independent delivery check.
            available = min(5., deadline - perf_counter() - 1.)
            if available < .5:
                trace["coverage_failure"] = "budget"
                return read, decision
            trace["coverage_retry"] = True
            # A supplementary extraction is optional. An outage, truncated
            # response or negative vote must not discard the verified first pass.
            try:
                await asyncio.wait_for(self.complete_claims(read, decision, trace, source, supplement, event_quote,
                                                            initial=verdict),
                                       timeout=available)
            except RECOVERY_ERRORS as exc:
                trace["coverage_failure"] = "timeout" if isinstance(exc, asyncio.TimeoutError) else "unavailable"
            retain(confirmed, self.book, decision)
        return read, decision

    async def reappraise(self, read, decision, verdict, trace, deadline, corroborated):
        """Replace only rejected appraisal fields, never the original grants."""
        clean = read.model_copy(update=dict(appraisal=None, feeling=None, reliability=None,
                                            mind=("", "", ""), plan=("none", "", "", "", 0),
                                            plan_execution=""))
        available = min(6., deadline - perf_counter() - 2.)
        if available < .5:
            trace["affect_reassessment"] = "budget"
            return clean

        async def propose_and_check():
            packet = dict(self.reader, confirmed_event=decision.event,
                          confirmed_parent=read.link if decision.parent else "")
            result = await request(self.model, reading_recovery.reassess("confirmed_event"), packet, 260, stage="affect_repair")
            revised = reading_recovery.merge_affect(clean.model_dump_json(), result, trace)
            # No reuse of the original vote, event label, corrected score or
            # authority. Verify the new candidate from the same raw source.
            async with input_check(self.judge, self.reader, trace) as retry:
                return revised, await retry.resolve(revised)

        try:
            revised, checked = await asyncio.wait_for(propose_and_check(), timeout=available)
        except RECOVERY_ERRORS as exc:
            trace["affect_reassessment"] = "timeout" if isinstance(exc, asyncio.TimeoutError) else "unavailable"
            return clean
        if not checked.confirms(revised, self.reader["player"]) or checked.parent != verdict.parent:
            trace["affect_reassessment"] = "event_mismatch"
            return clean
        if not checked.mind:
            trace["affect_reassessment"] = "rejected"
            return clean
        vote = verdict.model_copy(update=dict(mind=True, threat_review=checked.threat_review))
        # Rechecking an estimate must not overwrite the original claim
        # diagnostics, event authority, or evidence on a failed reassessment.
        assessment = {}
        restored = self.authorize(revised, vote, assessment, corroborated=corroborated)
        if not restored.mind or (restored.event, restored.parent) != (decision.event, decision.parent):
            trace["affect_reassessment"] = "invalid"
            return clean
        decision.mind = restored.mind
        for field in ("affect_status", "threat_assessment", "apology_repairs_threat"):
            if field in assessment:
                trace[field] = assessment[field]
            else:
                trace.pop(field, None)
        trace.pop("affect_unavailable", None)
        trace.pop("mind_rejected", None)
        trace.update(affect_reassessment="accepted", affect_recovered=True)
        return revised

    async def complete_claims(self, read, decision, trace, source=None, supplement=None, event_quote="", *,
                              initial=None):
        deadline = perf_counter() + 5.
        packet = dict(self.reader, recent=[], invalid=trace["claims"],
                      source_units=source_units(self.reader["player"]))
        if source and trace.get("source_gap"):
            packet["review_clauses"] = source.disclosures
        # A bad source citation and a bad extraction are separate errors.
        # Re-reading an already valid fact tempts the model to change its value.
        problems = trace.get("claim_rejections", {})
        citation_only = (problems and len(problems) == len(read.facts)
                         and set(problems.values()) <= {"invalid_span", "literal_outside_span"}
                         and not trace.get("invalid_claims") and not trace.get("incomplete_input"))
        # Choose the evidence unit from grammar, not the order in which
        # validators noticed an invalid clause ID, owner or value.
        # A report and an invitation both describe speech. When the generic
        # property review abstains, preserve the original candidate and ask
        # only for a fresh binding. No second turn or appraisal is proposed.
        reports = (not trace.get("source_gap") and not trace.get("invalid_claims")
                   and not trace.get("incomplete_input") and "unconfirmed" in trace["claims"]
                   and not read.recall and not decision.event and read.event == "none"
                   and read.action == "none" and read.confidence >= .88
                   and read.who in ("self", "other", "question") and bool(read.facts)
                   and all(c.domain in ("proposal", "experience") and c.operation == "add"
                           and not c.previous for c in read.facts))
        if reports:
            trace["recovery"] = "report_binding"
            revised = read
        elif (problems and not trace.get("invalid_claims") and not trace.get("incomplete_input")
                and read.who == "self" and needs_sentence_proof(read.facts, packet["player"])):
            trace["recovery"] = "sentence"
            packet["verify_sentence"] = True
            revised = read
        elif (source and source.disclosures and not read.recall and not trace.get("source_gap")
              and not trace.get("invalid_claims") and not trace.get("incomplete_input")
              and read.confidence >= .88 and split_claims(read.facts, packet["player"])):
            # Keep already bound literal values stable when only a second
            # clause's owner is unresolved. Approval still needs a new vote.
            trace["recovery"] = "split"
            packet["verify_split"] = True
            revised = read
        elif citation_only and not trace.get("source_gap"):
            packet["citation_errors"] = problems
            trace["recovery"] = "citation"
            revised = read
        else:
            if supplement:
                trace["overlapped_extraction"] = True
                raw = await supplement
            else:
                raw = await request(self.model, episodes.READ + reading_recovery.FACTS_ONLY, packet, 430, stage="fact_repair")
            revised = reading_recovery.supplement(read, raw)
            if not revised.facts:
                # This lane cannot change events or state. An empty set
                # of additional facts gives the reviewer nothing to approve.
                trace["coverage_failure"] = "no_gain"
                return
        if reports or (source and source.disclosures and revised.facts and not revised.recall
                and revised.event == "none" and revised.who in ("self", "other")
                and all(c.operation == "add" and not c.previous for c in revised.facts)):
            # A second full turn vote mixes appraisal, movement and references.
            # Re-derive only the disputed binding, without suggesting owners.
            properties = {str(i): dict(domain=c.domain, attribute=c.attribute, value=c.value)
                          for i, c in enumerate(revised.facts)}
            evidence = dict(player=packet["player"], source_units=packet["source_units"], properties=properties)
            schema = adjudication.FactBindings
            prompt = adjudication.REPORT_BINDINGS if reports else adjudication.PROPERTY_BINDINGS
            if all(c.domain == "proposal" for c in revised.facts):
                # Scene permission cannot adjudicate future intent. This vote
                # may only attribute a proposal and cannot authorize an action.
                prompt, schema = adjudication.INVITATION_BINDINGS, adjudication.InvitationBindings
            vote = await audit(self.judge, prompt, evidence, schema,
                               trace, "binding_review_ms")
            checked = vote.bind(revised.facts, packet["player"])
            if schema is adjudication.FactBindings and not event_quote:
                checked = reconcile_reports(read, initial, revised, checked, vote.rows,
                                            packet["source_units"], packet["player"])
        else:
            async with input_check(self.judge, packet, trace) as retry:
                checked = await self.review_claims(revised, retry, trace, source, deadline)
            if packet.get("verify_sentence") and not checked.whole_source:
                trace["coverage_failure"] = "unverified_sentence"
                return
        if event_quote:
            checked = checked.model_copy(update={"continuations": ()})
        from . import deferred
        deferred.remember_veto(trace, packet["player"], revised, checked)
        if checked.has_omission(packet["player"]):
            trace["coverage_failure"] = "omission"
            return
        details = {}
        correction = self.authorize(revised, checked, details, event_quote=event_quote)
        trace["supplement_status"] = details["claims"]
        trace["supplement_rejections"] = details.get("claim_rejections", {})
        if (not event_quote and set(details["claims"]) == {"confirmed"}
                and not set(decision.accepted).issubset(correction.accepted)):
            correction.accepted = keep_confirmed(decision.accepted, correction.accepted, initial, checked,
                                                 trace["claims"], packet["source_units"])
        extended = extend_report(decision.accepted, correction.accepted, details["claims"])
        if extended:
            correction.accepted = (extended,)
        elif not set(decision.accepted).issubset(correction.accepted):
            trace["coverage_failure"] = "lost_confirmed"
            return
        elif len(correction.accepted) <= len(decision.accepted):
            trace["coverage_failure"] = "no_gain"
            return
        decision.accepted = correction.accepted
        trace["initial_claims"] = trace["claims"]
        trace["initial_rejections"] = trace.pop("claim_rejections", {})
        trace["claims"] = details["claims"]
        trace["claim_scopes"] = details["claim_scopes"]
        if "claim_rejections" in details:
            trace["claim_rejections"] = details["claim_rejections"]
        if (any(item not in ("confirmed", "relationship", "merged") for item in details["claims"])
                or source and source.missing(revised.facts)):
            trace.update(coverage_failure="partial", incomplete_input=True)
            return
        trace["coverage_recovered"] = True
        trace.pop("incomplete_input", None)


async def confirm_named_point(judge, req, read, decision, trace):
    """Disambiguate a named target without showing the judge the proposed answer."""
    point = resolution.named_point(req, read, trace["preference_request"])
    if not point or decision.links or decision.action and decision.action != point:
        return False
    if trace["action_authorized"]:
        return decision.action == point
    available = {o.id: CATALOG[o.id].name for o in req.world.objects if o.visible and o.id in CATALOG}
    try:
        vote = await asyncio.wait_for(audit(
            judge, adjudication.NAMED_POINT, dict(player=req.input.text, available=available),
            adjudication.NamedPoint, trace, "intent_review_ms"), timeout=3.)
        trace["named_point_verified"] = vote.confirms(req.input.text, point.target_id)
    except RECOVERY_ERRORS:
        trace["named_point_verified"] = False
    if not trace["named_point_verified"]:
        return False
    decision.action = point
    return True


async def authorize_named_inspection(judge, req, read, decision, source, trace, line, verdict, *, rejected=False):
    """Settle a missing grant or conflicting subject without showing the judge the draft."""
    permission = trace.get("preference_request")
    if not source or req.input.source not in ("text", "asr"):
        return False
    if source.presentation == "voice" or permission == "decline":
        decision.action = None
        return False
    if (read.facts or read.recall or read.select or read.event != "none"
            or decision.links or decision.accepted or line and line.task):
        # Mixed requests keep the normal speech and evidence review.
        return False
    if decision.action and resolution.plain_inspection(source):
        names = resolution.named_targets(req.input.text)
        if names and names != {decision.action.target_id}:
            decision.action = None
            trace["action_check"] = "conflicting_targets"
            return False
        # A missing presentation label is not a denial. Keep already
        # authorized actions on the normal review and receipt paths.
        if not rejected or source.presentation == "show":
            return False
    candidate = resolution.named_inspection(req, read, decision, source)
    # A conflicting reading must not leave a command available to a later
    # retry or receipt fallback if the independent review fails.
    decision.action = None
    if (not candidate or not trace.get("action_authorized") or permission != "unknown"
            or not line or line.refs or line.task or not verdict or verdict.answers or verdict.answer_spans
            or verdict.roles != "aligned" or verdict.speech not in ("ok", "unsupported")
            or verdict.execution or verdict.request != "none"):
        return False
    objects = {o.id: CATALOG[o.id].name for o in req.world.objects if o.visible and o.id in CATALOG}
    try:
        vote = await asyncio.wait_for(audit(
            judge, adjudication.INSPECTION, dict(player=req.input.text, available=objects),
            adjudication.NamedPoint, trace, "intent_review_ms"), timeout=3.)
    except RECOVERY_ERRORS:
        return False
    if not vote.confirms(req.input.text, candidate.target_id):
        return False
    decision.action = candidate
    trace["action_check"] = "literal_inspection"
    return True


async def gesture_intent(judge, text, trace):
    """Confirm the whole utterance without showing a proposed prop or action."""
    try:
        return await asyncio.wait_for(audit(
            judge, adjudication.GESTURE, dict(player=text), adjudication.GestureRequest,
            trace, "intent_review_ms"), timeout=3.)
    except RECOVERY_ERRORS:
        return None


async def reconcile_gesture(judge, req, read, review, decision, chosen, trace):
    """Resolve a split vote with the original request, never the proposed speech."""
    text = req.input.text
    # The examiner can reject a concrete prop proposal while explicitly
    # approving a different, unbound selection request. Never reverse a
    # rejected recommendation, or let the actor grant permission.
    permission = trace.get("preference_request", "unknown")
    omitted = read.action == "none" and not read.target and permission not in ("decline", "character", "recall")
    unbound = (read.action in ("look_at", "point_at") and not trace["action_authorized"]
               and permission == "choose")
    # Missing the second clause of a question is distinct from a veto.
    # Only a fresh reading of the full request can resolve that split.
    disputed = ((permission == "character" and read.action in ("look_at", "point_at")
                 or permission == "recall" and read.action in ("look_at", "point_at", "recommend"))
                and read.recall and review.request == "recommend" and review.grounded == "memory"
                and len(read.select) == 1 and read.select == review.answers
                and len(chosen) == 1 and chosen[0].entry.subject_id == "player")
    split = (read.action == "recommend" and decision.reason == "recommend"
             and permission == "choose" and review.request == "none")
    # A short literal answer may be classified as present despite agreement
    # on the record. speech_issue has already checked its exact value.
    supported = (review.grounded == "memory" or
                 review.grounded == "present" and read.recall and bool(read.select)
                 and set(review.answers) == set(read.select))
    requested = review.request == "recommend" or permission == "choose"
    # The analyst's confidence concerns interpretation and writes. A missed
    # command can be proposed independently by two other reviewers. Require
    # a third, blind, verbatim vote for the player before acting on that split.
    independent = (omitted and permission == "choose" and review.request == "recommend"
                   and review.grounded == "memory" and not read.facts and read.event == "none"
                   and read.who not in ("sensor", "other") and len(chosen) == 1
                   and chosen[0].entry.subject_id == "player")
    reliable = read.who in ("self", "question") and read.confidence >= .85
    if (not (omitted or unbound or split or disputed) or decision.action or decision.reason and not split
            or req.input.source not in ("text", "asr") or not (reliable or independent)
            or not requested or not supported
            or len(chosen) != 1 or chosen[0].entry.category != "preference"
            or read.period not in ("current", "usual") or not semantic.direct_request(text)
            or not (point := recall.unique_point(req, chosen))
            or read.target and read.target != point.target_id):
        return read
    if "gesture_confirmed" not in trace:
        vote = await gesture_intent(judge, text, trace)
        trace["gesture_confirmed"] = bool(vote and vote.confirms(text))
        if disputed or not reliable:
            trace["player_choice_verified"] = trace["gesture_confirmed"] and vote.owner == "player"
            trace["gesture_confirmed"] = trace["player_choice_verified"]
    if trace["gesture_confirmed"]:
        decision.action = point
        decision.reason = "confirmed_choice"
        return read.model_copy(update={"action": "recommend"})
    return read


async def reviewed_event(model, judge, packet, line, eligible, trace, required=()):
    from . import event_recovery
    return await event_recovery.reviewed_event(model, judge, packet, line, eligible, trace,
                                               request=request, audit=audit, required=required)


def isolated_gap(binding, source):
    """Only a pure recall request can be answered by uncertainty alone."""
    return (binding and binding.missing and not source.disclosures and source.presentation != "show"
            and len(source.questions) == 1 and source.questions[0][0] == "memory")


async def prepare_answer(model, judge, observer, base, book, trace):
    """Work from the independent question only. No state writes or voice tickets.

    A closed biography and an empty ledger have a source set independent
    of the proposed response. Do not send the contested text to the other
    generator. Final authority still belongs to the checked turn below.
    """
    source = await asyncio.shield(observer)
    if not source or source.presentation == "show" or source.disclosures:
        return
    parts = source.questions
    if (source.question == "biography" and len(parts) >= 2
            and all(kind == "setting" for kind, _ in parts)):
        questions = [text for _, text in parts]
        speech = await life_history.reconstruct(model, judge, audit, base, questions, trace)
        return "setting", speech
    binding = event_scope.bind(book, source)
    if isolated_gap(binding, source):
        trace["unresolved_event"] = True
    elif book.handles or source.question != "other" or len(parts) != 1 or parts[0][0] != "memory":
        return
    return await checked_uncertainty(model, judge, base, trace)


async def checked_uncertainty(model, judge, base, trace):
    """Generate from an empty view. No rejected assertion reaches either model."""
    choices = await audit(model, adjudication.ALTERNATIVES, {}, adjudication.Alternatives, trace, "response_ms")
    for text in choices.options:
        phrase = text.strip()
        if (2 <= len(phrase) <= 36 and acting.safe_text(phrase)
                and not working.repeated(phrase, base["previous"]) and norm(phrase) != norm(base["player"])):
            vote = await audit(judge, adjudication.ADMISSION, dict(speech=phrase), adjudication.Admission,
                               trace, "stance_review_ms")
            if vote.accepts(phrase):
                return "empty", phrase
            break


async def prepared_text(task, lane, trace, deadline=None):
    if task is not None:
        try:
            if task.done():
                result = task.result()
            else:
                timeout = max(0., deadline - perf_counter()) if deadline is not None else 1.5
                result = await asyncio.wait_for(task, timeout)
        except RECOVERY_ERRORS:
            trace["early_check"] = "unavailable"
        else:
            if result and result[0] == lane:
                trace["early_check"] = lane
                return result[1]
    return None


async def isolated_admission(core, judge, req, packet, correction, book, read, decision, scope, trace, old,
                             prepared=None):
    """After a verified evidence gap, neither generator nor critic sees the disputed premise."""
    async def check(candidate):
        return await audit(judge, adjudication.ADMISSION, candidate, adjudication.Admission,
                           trace, "stance_review_ms")

    def usable(candidate, *, independently_approved=False):
        return (2 <= len(candidate.speech) <= 36
                and not checked_references(candidate, read, book, packet, scope)
                and norm(candidate.speech) != norm(packet["player"])
                and (independently_approved or not old or norm(candidate.speech) != norm(old.speech))
                and not working.repeated(candidate.speech, correction["previous"]))

    phrase = await prepared_text(prepared, "empty", trace)
    if phrase:
        # Construct only from the separately approved speech. No exposure
        # to a guessed answer, plan, evidence handles or tone from the draft.
        safe = Delivery(speech=phrase, refs=[], move="speak", gaze="player", gesture="none",
                        tone="soft", face="neutral", strength=.35)
        # An unpublished draft is not part of conversation history. Two
        # isolated calls can independently arrive at the same short phrase.
        if usable(safe, independently_approved=True):
            trace.update(abstention_verified=True, admission_verified=True)
            return commit_performance(req, packet, book, input_only(decision), safe, None, trace)
    async with ReviewStream({"speech"}, check) as review:
        line = await perform(core.provider, correction, trace, review)
        if line.refs or line.task or line.history or line.move != "speak":
            raise ValueError("review_unsupported")
        vote = await review.resolve(line) if usable(line) else None
    if vote is None:
        # Repetition and an unsupported claim are different failures.
        # No rejected or prior dialogue is sent to the fresh generator.
        trace["admission_revision"] = "form"
        choices = await audit(core.provider, adjudication.ALTERNATIVES, {},
                              adjudication.Alternatives, trace, "response_ms")
        versions = (line.model_copy(update={"speech": s.strip()}) for s in choices.options)
        alternative = next((item for item in versions if usable(item)), None)
        if not alternative:
            raise ValueError("review_unsupported")
        line = alternative
        vote = await check(dict(speech=line.speech))
    if not vote.accepts(line.speech):
        trace["admission_rejected"] = True
        raise ValueError("review_unsupported")
    trace.update(abstention_verified=True, admission_verified=True)
    safe = line.model_copy(update=dict(gesture="none", gaze="player", movement="stay"))
    return commit_performance(req, packet, book, input_only(decision), safe, None, trace)


async def check_abstention(judge, text, line, eligible, trace):
    # Visible props are candidates, never proof of a past interaction. Even
    # a hedged answer may introduce one without a supporting reference.
    if any(norm(o.name) in norm(line.speech) and norm(o.name) not in norm(text)
           for o in CATALOG.values() if len(o.name) > 1):
        return ""
    view = dict(玩家原話=text, 回話=line.speech, evidence=perspective.views(eligible))
    result = await audit(judge, adjudication.ABSTENTION, view, adjudication.Uncertainty,
                         trace, "stance_review_ms")
    if result.assumed_context.strip() and not result.answerable:
        trace["unsupported_premise"] = True
    clause = result.independent_clause(line.speech)
    if clause and acting.safe_text(clause):
        # The critic sees no player history, premise or rejected suffix. A
        # standalone admission cannot authorize a plan, fact or scene action.
        try:
            vote = await asyncio.wait_for(audit(
                judge, adjudication.ADMISSION, dict(speech=clause), adjudication.Admission,
                trace, "stance_review_ms"), timeout=3.)
        except RECOVERY_ERRORS:
            return ""
        if vote.accepts(clause):
            trace["admission_verified"] = True
            return clause
        return ""
    return line.speech if result.matches(line) else ""


async def verify_unlinked(judge, base, line, trace):
    """Test the exact same reaction without any unselected history.

    No paraphrase and no access to any cited record. An actor attaching
    unrelated handles cannot promote them into memories of this encounter.
    """
    spoken = line.model_copy(update={"refs": []})
    context = perspective.social_context(base)
    view = delivery_view(context, None, spoken, False)
    try:
        vote = await asyncio.wait_for(review_reply(judge, view, (), trace), 2.5)
    except RECOVERY_ERRORS:
        return None
    if adjudication.present_candidate(spoken, vote, base["player"], base["previous"]):
        return spoken, vote
    return None


async def present_only(voice, judge, packet, previous, trace):
    """Degrade to a read-only social response when analysis is unavailable."""
    try:
        line, verdict, _ = await asyncio.wait_for(voice, 3.)
        if isinstance(verdict, PassiveCheck) and not verdict.coherent:
            return None
        if not adjudication.present_candidate(line, verdict, packet["player"], previous):
            return None
        check = await asyncio.wait_for(audit(
            judge, adjudication.PRESENT_ONLY, dict(player=packet["player"], speech=line.speech),
            adjudication.PresentOnly, trace, "present_review_ms"), 3.)
    except RECOVERY_ERRORS:
        return None
    if not check.permits(line.speech):
        return None
    display = line.model_copy(update=dict(movement="stay", gesture="none", gaze="player"))
    trace.update(response_only=True, phase="response_only", presented="speak")
    decision = semantic.Decision(embodied=True, reason="response_only", direction=acting.direct(display, None))
    return Proposal(speech_before=display.speech, actions=[], memory_refs=[]), decision, []


async def private_response(model, judge, trace):
    """The model gets only the boundary category. Never relay, remember or act on this input."""
    trace.update(flow="episodes", isolated=True, phase="privacy")
    raw = await request(model, episodes.PRIVACY, {}, 90, stage="privacy")
    item = json.loads(raw)
    text = item.get("speech") if isinstance(item, dict) else None
    if not isinstance(text, str) or not text.strip() or len(text) > 64 or not acting.safe_text(text):
        raise ValueError("unreliable_input")
    review = await audit(judge, adjudication.SPEECH + "\n只允許婉拒交換私密資訊，其他回覆一律 ooc。",
                         {"以寧草稿": {"speech": text, "refs": [], "move": "speak"}},
                         SpeechAudit, trace, "speech_review_ms")
    if review.speech != "ok" or review.roles != "aligned" or review.grounded != "present" or review.answers:
        raise ValueError("review_unsupported")
    return Proposal(speech_before=text, actions=[], memory_refs=[]), semantic.Decision(
        embodied=True, reason="privacy"), []


async def run(dialogue, req, trace, confirmed):
    core = dialogue.core
    model = core.provider
    judge = model.reviewer or model
    started = perf_counter()
    if req.input.source in ("text", "asr"):
        await model_request.admit_foreground(model, judge, trace)
    if (req.input.source in ("text", "asr") and semantic.PRIVATE.search(req.input.text)
            and not semantic.INSTRUCTION.search(req.input.text) and not semantic.FORBIDDEN.search(req.input.text)
            and (req.input.confidence is None or req.input.confidence >= .7)):
        return await private_response(model, judge, trace)
    book, packet, previous, avoid, now = snapshot(dialogue, req, trace)
    trace.update(phase="understand", retrieval_ms=elapsed(started), review_path="independent",
                 flow="episodes", repairs=0)
    card = acting.card()
    # Stage directions, scripted welcomes and conditional examples are not
    # memories. Keep personal style and canon, add props only when grounded.
    author = card.pop("author")
    card.pop("motive", None)
    card["author"] = {k: author[k] for k in ("meeting", "turning", "past", "repair") if k in author}
    base = dict(packet, character=card, avoid_phrasing=avoid)
    # Only the proposal sees characterization. Independent evidence review
    # receives the bounded sensor, input and ledger projection below.
    recent = packet["recent"][-2:]
    if "feedback" in packet["continuity"] and not any(row["player"] for row in recent):
        # A handoff or a gaze can fill the short review window without the
        # player having said anything new. Keep the last actual words in view.
        last = next((row for row in reversed(packet["recent"]) if row["player"]), None)
        if last:
            recent = [last, *recent]
    reader = dict(evidence=book.evidence, player_profile=packet["player_profile"],
                  day=book.day, source=packet["scene"]["source"],
                  recent=recent, state=packet["state"],
                  continuity=packet["continuity"], senses=packet["scene"]["senses"],
                  objects=packet["scene"]["objects"], pointing=packet["scene"].get("pointing"),
                  player=packet["player"])
    if book.event_history:
        reader["history_index"] = book.event_history.hints()
    base["previous"] = previous
    try:
        return await decide_turn(core, judge, req, reader, book, packet, base, now, trace, confirmed,
                                 started + turn_budget(model))
    except ValueError as exc:
        # A semantic refusal can never authorize its draft. The only
        # alternative is a new, independently approved fact-free statement.
        # Transport failures, safety vetoes and cancellation do not retry.
        reason = str(exc)
        remaining = started + turn_budget(model) - perf_counter()
        if (reason not in {"review_missing", "review_unsupported", "review_owner", "review_time"}
                or not reactions.enabled() or not core.preview or reactions.published()
                or req.input.source not in ("text", "asr") or core.mode != "FullSystem"
                or trace.get("admission_rejected") or trace.get("unresolved_event")
                or trace.get("action_authorized") or trace.get("phase") != "deliver"
                or semantic.INSTRUCTION.search(packet["player"]) or semantic.FORBIDDEN.search(packet["player"])
                or not confirmed.decision or remaining < 1.):
            raise
        trace["delivery_error"] = reason
        alternative = await asyncio.wait_for(checked_uncertainty(model, judge, base, trace), remaining)
        if not alternative:
            raise
        return uncertainty_response(req, packet, book, confirmed.decision, trace, alternative[1])
    finally:
        trace["pipeline_ms"] = elapsed(started)


def delivery_view(base, read, line, passive):
    projection = {name: getattr(line, name) for name in perspective.SPEECH_FIELDS}
    view = perspective.speech_review(base, projection)
    if passive:
        view.update(state=base["state"], feeling=read.feeling._asdict())
    return view


async def inspect_delivery(core, pipeline, base, read, line, overlap, *, passive, opening=None):
    shared = opening and opening.header and opening.header.delivery == line
    ticket = opening.ticket if shared else ready_for_voice(core, line, read, overlap.ticket if overlap else None)
    verdict = await pipeline.resolve(passive, delivery_view(base, read, line, passive))
    return line, verdict, ticket


async def read_source(judge, text, trace, recent=()):
    """Read a follow-up without showing the current proposal or selected evidence."""
    view = dict(player=text, source_units=source_scope.source_units(text))
    heard = [t for t in recent[-2:] if t.get("yining") and not t.get("cut")]
    if heard:
        view["topic"] = perspective.dialogue(
            [dict(player=t["player"][:180], yining=t["yining"][:135]) for t in heard])
    # Preserve one in-flight observation under congestion. Cutting a slow
    # read at 3.5 s and allowing the replacement only 1.5 s wastes both.
    # The restricted fallback is for an actual failure with time left.
    budget = min(9., getattr(judge, "budget", 9.))
    deadline = perf_counter() + budget
    try:
        answer = await asyncio.wait_for(
            audit(judge, source_scope.PROMPT, view, source_scope.SourceScope, trace, "source_ms"), budget)
    except RECOVERY_ERRORS as exc:
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500:
            raise
        trace["source_unavailable"] = True
        # This fallback can require more checks but cannot authorize a
        # physical gesture, write a record, or assert ownership.
        remaining = deadline - perf_counter()
        if remaining <= 0:
            trace["coverage_unverified"] = True
            return None
        try:
            recovered = await asyncio.wait_for(
                audit(judge, source_scope.QUESTION_ONLY, view, source_scope.QuestionScope,
                      trace, "source_ms"), remaining)
        except RECOVERY_ERRORS:
            trace["coverage_unverified"] = True
            return None
        answer = source_scope.SourceScope.voice_only(recovered)
        trace["source_recovered"] = True
    result = answer.grounded(text)
    if result.questions:
        trace["question_kinds"] = [kind for kind, _ in result.questions]
    trace.update(source_owner=result.owner, presentation_request=result.presentation, question=result.question,
                 question_count=len(result.questions))
    return result


PASSIVE_GRACE_SECONDS = 1.4


async def _passive_vote(voice, review, read, trace):
    """Give the narrow vote priority. Only overlap a slow vote with an input check."""
    if review.task is None:
        done, _ = await asyncio.wait((voice,), timeout=PASSIVE_GRACE_SECONDS)
        if not done:
            # Reuse the stream's normal projection, equality check and cleanup.
            # A speculative check cannot authorize a write or alter the reading.
            review.start_validated(read)
            trace["input_review_overlap"] = True
    try:
        _, critic, _ = await voice
    except RECOVERY_ERRORS:
        # Independent input can still survive a failed performance.
        return None
    vote = passive_authority(critic)
    if vote and review.task is not None:
        # Do not reset JointStream here: its checked draft and preview are valid.
        await finish(review.task)
    return vote


async def decide_turn(core, judge, req, reader, book, packet, base, now, trace, confirmed, deadline):
    """Make one decision. Only a failed or absent performance is regenerated."""
    started = perf_counter()
    model = core.provider
    ambient = req.input.source == "ambient"
    handoff = ambient and "handoff" in packet["scene"]
    overlap = VoiceOverlap(core, trace) if core.preview and (not ambient or handoff) else None
    lane = InputLane(model, judge, reader, book, req, packet["notes"], now)
    review = input_check(judge, reader, trace, overlap)
    joint = req.input.source in ("text", "asr") and not perspective.contact(packet["scene"])
    observer = None
    pipeline = None
    revisions = []
    opening = None
    first = None
    if joint:
        if (reactions.enabled() and core.preview and core.mode == "FullSystem"
                and not reader.get("pointing") and not packet["scene"].get("handoff")
                and not semantic.INSTRUCTION.search(reader["player"])
                and not semantic.FORBIDDEN.search(reader["player"])):
            opening = oral.Opening(core, req, book, base["previous"], trace, started, confirmed)
            first = speech_scope.FirstReview(opening)

        def on_header(header):
            if header:
                first.offer(delivery_view(base, None, header.delivery, False))
            else:
                first.finish()

        def on_route(route, raw):
            return first.route(route, raw, reader["player"], lambda line: perspective.speech_review(base, line), trace)

        async def check_speech(passive, view):
            # Do not let cancellation of an early draft cancel the independent
            # reading of the player. Both draft checks share the same source.
            independent = opening is not None and not passive
            scope = await asyncio.shield(observer)
            if trace.get("coverage_unverified"):
                # No speech review can restore a missing question boundary.
                # Preserve the independent input vote and skip the doomed RPC.
                trace["skipped_unusable_review"] = True
                return None
            if independent and (combined := first.reuse(view)):
                return combined
            isolated = (scope and len(scope.questions) == 1
                        and (not book.handles or isolated_gap(event_scope.bind(book, scope), scope)))
            if independent and not isolated and (parts := answer_plan.scope_for(judge, scope, book, view, trace)):
                checked = await answer_plan.review(judge, parts, view, trace)
                if checked:
                    opening.reviewed(view["以寧草稿"], checked, scope)
                    task = checked.prepare(model, judge, view, trace, min(6., deadline - perf_counter() - 2.))
                    if task:
                        revisions.append(task)
                    return checked
            view = perspective.review_sources(view, scope)
            if binding := event_scope.bind(book, scope):
                view = binding.restrict(view)
            vote = await review_reply(judge, view, scope.questions if scope else (), trace,
                                      passive=passive, opening=independent)
            if independent:
                opening.reviewed(view["以寧草稿"], vote, scope)
            return vote

        pipeline = DraftAudit(check_speech, trace)
        room_question = semantic.room_topic(req, now, question=True)

        def read_only(source):
            # Questions have their own answer coverage and source obligations.
            # Start both reviews on the closed projections. Waiting to see if
            # the speech judge also grants a passive vote serializes them.
            return bool(source and not room_question and not source.disclosures
                        and not source.questions
                        and not source.premise and source.presentation == "unspecified"
                        and source.question == "other" and not trace.get("source_unavailable"))

        def can_combine(observed, line, source):
            return read_only(source) and passive_candidate(observed, line, reader, base["previous"], trace)

        def combine(observed, raw):
            if not passive_read(observed, reader, trace):
                return False
            if not observer.done() or observer.cancelled() or observer.exception():
                return False
            scope = observer.result()
            if not read_only(scope):
                return False
            if not isinstance(raw, dict) or not perspective.SPEECH_FIELDS <= raw.keys():
                return True
            candidate = delivery({"tone": "gentle", "strength": .5, "gaze": "player", **raw})
            if not can_combine(observed, candidate, scope):
                return False
            pipeline.offer(True, delivery_view(base, observed, candidate, True))
            trace["combined_draft"] = True
            return True

        def start_audit(line):
            pipeline.offer(False, delivery_view(base, None, line, False))

        review = JointStream(review, overlap, start_audit=start_audit, reset_audit=pipeline.reset,
                             trace=trace, combine=combine, opening=opening,
                             on_header=on_header if first else None, on_route=on_route if first else None,
                             withdraw=first.withdraw if first else None)
    async with review:
        view = joint_view(reader, base) if joint else reader
        reading = asyncio.create_task(read_input(model, view, trace, review))
        blind = None
        if joint:
            def ensure_blind():
                nonlocal blind
                if blind is None:
                    blind = asyncio.create_task(read_source(judge, reader["player"], trace, reader["recent"]))
                return blind

            if first:
                # Invalid JSON, early cancellation and legacy responses without
                # an oral header must never leave the observer waiting for it.
                reading.add_done_callback(first.finish)
                if any(mark in reader["player"] for mark in ("?", "？")):
                    # Prefetch only. Punctuation cannot establish ownership,
                    # an interrogative, memory evidence or a permission.
                    ensure_blind()
            observer = asyncio.create_task(first.observe(judge, trace, ensure_blind)) if first else ensure_blind()
        prepared = (asyncio.create_task(prepare_answer(model, judge, observer, base, book, trace))
                    if observer else None)
        voice = None
        try:
            try:
                read = await reading
            except RECOVERY_ERRORS as exc:
                if reactions.published():
                    raise
                if not joint or (str(exc) not in ("invalid_reading", "invalid_judgment")
                                 and not isinstance(exc, (httpx.TransportError, asyncio.TimeoutError))):
                    raise
                source = await observer
                if not source or source.questions or source.question != "other":
                    raise
                voice = asyncio.create_task(reviewed_line(core, judge, base, trace, reading))
                safe = await present_only(voice, judge, packet, base["previous"], trace)
                if safe is None:
                    raise
                return safe
            if first:
                first.restrict(read)
                if first.opening.closed or read.facts:
                    # A write requires the raw-source reader even when speech
                    # succeeds. Start it when the actor stream closes, never
                    # behind the oral vote. Share it with the format fallback.
                    ensure_blind()
            required = first and (read.facts or read.event != "none" or read.action != "none")
            if (joint and review.standalone and review.line and review.task is None
                    and (required or not (first and first.immediate and not first.opening.closed)
                         and observer and not observer.done())):
                # A standalone speech vote cannot also authorize input.
                # The validated input projection does not depend on scope.
                review.start_validated(read)
                trace["input_review_overlap"] = True
            try:
                source = await observer if observer else None
                if first and first.needs_blind(read, source):
                    trace["blind_input_review"] = True
                    source = await ensure_blind()
            except RECOVERY_ERRORS:
                # A speech-side outage cannot retract an in-flight, independent
                # input vote. Only direct additions and event-only readings may
                # proceed without the blind reader's veto/ownership checks.
                if (first and review.task is not None and read.action == "none" and not read.target
                        and read.page == "none" and read.plan[0] == "none" and not read.plan_execution
                        and not read.recall and not read.link and (read.facts or read.event != "none")
                        and (not read.facts or len(source_units(reader["player"])) == len(read.facts) == 1
                             and read.facts[0].operation == "add" and not read.facts[0].previous
                             and read.facts[0].domain != "proposal")):
                    trace["source_unavailable"] = True
                    try:
                        await lane.understand(read, review, trace, confirmed, deadline, source=None)
                    except RECOVERY_ERRORS:
                        trace["independent_input_failed"] = True
                raise
            if source and source.questions:
                base["questions"] = source.questions
            # DraftAudit compares the input to check_speech, which applies
            # the source restrictions itself. Restrict only the later repair
            # context here, or we would restart an identical judgment.
            audit_base = base
            if binding := event_scope.bind(book, source):
                base = binding.restrict(base)
                trace["event_scope"] = dict(**base["event_scope"], matches=len(binding.allowed))
            draft = review.line if joint else None
            trace["route"] = "joint" if draft else "staged"
            trace["audit_mode"] = "independent"
            override = None
            if draft:
                trace["draft_ms"] = trace["interpret_ms"]
                passive = not review.standalone and can_combine(read, draft, source)
                voice = asyncio.create_task(inspect_delivery(
                    core, pipeline, audit_base, read, draft, overlap, passive=passive, opening=opening))
                if passive:
                    override = await _passive_vote(voice, review, read, trace)
                    if override:
                        trace["audit_mode"] = "passive"
                        read = read.model_copy(update={"mind": ("", "", "")})
            try:
                read, decision = await lane.understand(read, review, trace, confirmed, deadline, override, source)
            except RECOVERY_ERRORS as exc:
                if reactions.published():
                    raise
                if not joint or confirmed.decision is not None or (
                        str(exc) not in ("invalid_reading", "invalid_judgment")
                        and not isinstance(exc, (httpx.TransportError, asyncio.TimeoutError))):
                    raise
                if (source and source.questions and opening and draft and voice
                        and not source.disclosures and source.presentation != "show"
                        and answer_plan.eligible(read, semantic.Decision(), draft, trace)):
                    # The state lane granted nothing. Only an already verified,
                    # unchanged, read-only reply can survive its failure.
                    candidate, vote, ticket = await voice
                    if (candidate == draft and isinstance(vote, answer_plan.Audit)
                            and vote.records(candidate, book) is not None
                            and vote.complete_candidate(candidate, reader["player"], base["previous"])):
                        trace.update(response_only=True, input_deferred=True, phase="response_only")
                        safe = semantic.Decision(embodied=True, reason="response_only")
                        return commit_performance(req, packet, book, safe, candidate, ticket, trace)
                if not source or source.questions or source.question != "other":
                    raise
                if voice is None:
                    voice = asyncio.create_task(reviewed_line(core, judge, base, trace, reading))
                result = await present_only(voice, judge, packet, base["previous"], trace)
                if result is None:
                    raise
                return result

            bound = BoundTurn.bind(read, decision, trace)
            trace["input_ready_ms"] = elapsed(started)
            if opening:
                opening.check_authority(decision)
            if opening and reactions.published():
                return opening.result(input_only(decision))
            if joint and trace.get("coverage_unverified"):
                trace["phase"] = "deliver"
                raise ValueError("review_missing")
            base["decision"] = bound.view()
            if handoff:
                base["initiative"] = dict(received=packet["scene"]["handoff"])
                trace["policy"] = "handoff"
            elif ambient:
                trace["invitation"] = core.dialogue.working.conversation_space(
                    req, trace.get("invitation", "unspecified"), reader["recent"])
                plan = agenda.initiative(decision.mind, book.goals, packet["continuity"]["opportunities"])
                base["initiative"] = dict(plan=plan, feeling=bound.feeling, goal=bound.goal,
                                          invitation=trace.get("invitation", "unspecified"))
                trace["policy"] = "initiative"
            if not draft:
                voice = asyncio.create_task(reviewed_line(core, judge, base, trace, reading, overlap=overlap, scope=source))
            stale = (read.event != bound.event or trace.get("affect_recovered")
                     or trace.get("assessment") or not decision.mind
                     or (trace.get("revision_context") and draft and draft.refs))
            lookup = (oral.factual_projection(read, decision, source, draft, trace)
                      if draft and stale and opening else None)
            by_question = opening and answer_plan.eligible(read, decision, draft, trace)
            if (draft and stale and not lookup and not by_question and not voice.done()
                    and not _may_need_empty_lookup(book, source, read, decision, trace)):
                # Only a genuinely empty lookup can still need the old vote.
                await finish(voice)
                await pipeline.reset()
                trace["obsolete_audit_cancelled"] = True
                line = verdict = ticket = None
            else:
                try:
                    line, verdict, ticket = await asyncio.wait_for(voice, timeout=min(12., model.budget * .35))
                except RECOVERY_ERRORS + (TypeError,) as exc:
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500:
                        raise
                    trace["delivery_fault"] = type(exc).__name__
                    line = verdict = ticket = None
            trace["reviews_joined_ms"] = elapsed(started)
            if opening:
                opening.closed = True
                if reactions.published():
                    return opening.result(input_only(decision))
            if by_question and isinstance(verdict, answer_plan.Audit) and line == draft:
                trace["phase"] = "deliver"
                checked_line = await answer_plan.assemble(
                    model, judge, delivery_view(audit_base, read, draft, False), verdict, draft,
                    base["previous"], trace, min(6., deadline - perf_counter() - 2.))
                if checked_line:
                    trace["consistency"] = "per_question"
                    if checked_line != draft:
                        ticket = ready_for_voice(core, checked_line, read, ticket)
                    return commit_performance(req, packet, book, input_only(decision), checked_line, ticket, trace)
                # An unverified full reply must never be reconsidered under a
                # broader global permission after an item has failed.
                raise ValueError("review_missing")
            # A changed interpretation invalidates its draft, never its independently verified input.
            if isinstance(verdict, PassiveCheck) and not verdict.coherent:
                trace["assessment"] = "incoherent_delivery"
            if draft and empty_lookup(book, source, read, decision, verdict, trace):
                # The original performance must be discarded even if the
                # emotion changed. Do not write another one just to discard it.
                return await empty_response(core, judge, req, packet, base, book, read, decision, verdict,
                                            source, trace, line, prepared)
            if (lookup and line == draft and lookup.approve(
                    verdict, source, book, req.input.text, base["previous"])):
                trace["consistency"] = "verified_lookup"
                stale = False
            if draft and (stale or trace.get("assessment")):
                # This is the first performance for the confirmed interpretation.
                # It retains the same single correction as a staged performance.
                trace["consistency"] = "rebind"
                context = perspective.response_context(base, read, decision, source)
                if trace.get("revision_context") and not decision.accepted:
                    context = perspective.social_context(context)
                line, verdict, ticket = await reviewed_line(core, judge, context, trace, reading, scope=source)
            return await deliver(core, judge, req, packet, base, book, read, decision, line,
                                 verdict, ticket, reading, trace, source, deadline, prepared)
        finally:
            if opening:
                opening.closed = True
            await finish(*(t for t in (reading, voice, observer, prepared, blind) if t))
            if pipeline:
                await pipeline.reset()
            await finish(*revisions)


def _may_need_empty_lookup(book, source, read, decision, trace):
    if (not source or source.question != "other" or source.presentation == "show"
            or book.handles or trace.get("coverage_unverified") or len(source.questions) > 1):
        return False
    if source.questions:
        if (source.questions[0][0] != "memory" or source.presentation not in ("unspecified", "voice")
                or trace.get("preference_request") == "choose"):
            return False
    elif trace.get("preference_request") != "recall":
        return False
    return (read.who == "question" and read.recall and not read.facts and read.action == "none"
            and not decision.event and not decision.action and not decision.accepted and not decision.links)


def empty_lookup(book, source, read, decision, verdict, trace):
    if not _may_need_empty_lookup(book, source, read, decision, trace):
        return False
    if not verdict:
        return not source.questions
    return verdict.request == "none" and not verdict.execution


def uncertainty_response(req, packet, book, decision, trace, phrase):
    trace.update(clarification=True, abstention_verified=True, admission_verified=True)
    line = Delivery(speech=phrase, refs=[], move="speak", gaze="player", gesture="none",
                    tone="soft", face="neutral", strength=.35)
    return commit_performance(req, packet, book, input_only(decision), line, None, trace)


async def empty_response(core, judge, req, packet, base, book, read, decision, verdict, source, trace, line, prepared):
    correction = dict(base)
    perspective.limit_recall(correction, hide_premise=True)
    trace.update(phase="deliver", time_window=read.period, empty_lookup=True, evidence_free_repair=True, repairs=1)
    scope = resolution.EvidenceScope.resolve(book, packet["player"], read, verdict, source)
    return await isolated_admission(core, judge, req, packet, correction, book, read,
                                    decision, scope, trace, line, prepared)


async def deliver(core, judge, req, packet, base, book, read, decision, line, verdict, ticket, reading, trace,
                  source, deadline, prepared=None):
    model = core.provider
    previous = base["previous"]
    ambient = req.input.source == "ambient"
    handoff = ambient and "handoff" in packet["scene"]
    trace["phase"] = "deliver"
    trace["proposed_window"] = read.period
    trace["reviewed_window"] = verdict.period if verdict else ""
    read = resolution.reconcile_period(book, read, verdict, line)
    trace["time_window"] = read.period
    scope = None
    questions = base.get("questions", [])
    binding = event_scope.bind(book, source)
    if isolated_gap(binding, source):
        # A combined early review can be superseded by a blind reader
        # after the prepared task finished without a retrieval question.
        phrase = await prepared_text(prepared, "empty", trace, deadline)
        expected = trace.get("unresolved_event")
        trace["unresolved_event"] = True
        if not phrase and not expected and deadline > perf_counter():
            fresh = await asyncio.wait_for(checked_uncertainty(model, judge, base, trace), deadline - perf_counter())
            phrase = fresh[1] if fresh else None
        if not phrase:
            raise ValueError("review_missing")
        return uncertainty_response(req, packet, book, decision, trace, phrase)
    if trace.get("coverage_unverified"):
        # Approved facts survive, but do not certify an answer or replace
        # an unchecked oral task with an actuator receipt.
        raise ValueError("review_missing")
    # One spoken obligation must survive an omitted gesture label as long
    # as any channel is proposing an operation. Ordinary single questions
    # use the existing whole-answer review and its uncertainty checks.
    domains = {kind for kind, _ in questions}
    if (len(questions) == 1 and not decision.parent and source and source.presentation in ("unspecified", "voice")
            and read.action == "none" and not decision.action and trace.get("preference_request") != "choose"
            and verdict and not verdict.execution and verdict.request == "none"):
        questions = []
    setting = (source and source.question in ("biography", "prop") and (not read.select or source.owner == "character")
               and not decision.accepted and not decision.action and not decision.event and not decision.links
               and read.action == "none" and not domains.intersection({"memory", "feeling"}))
    # The absence of evidence is known before the first speech vote.
    # A hedged guess is still unsafe even when that vote says "unknown".
    if empty_lookup(book, source, read, decision, verdict, trace):
        return await empty_response(core, judge, req, packet, base, book, read, decision, verdict,
                                    source, trace, line, prepared)
    if (not questions and read.action == "inspect"
            and await authorize_named_inspection(judge, req, read, decision, source, trace, line, verdict)):
        return receipt_performance(req, decision, trace)
    if (not questions and line and verdict and not line.refs and not line.task and not verdict.answers
            and verdict.roles == "aligned" and verdict.speech not in ("ooc", "owner", "time")
            and (not trace["action_authorized"] or verdict.request == "recommend")
            and await confirm_named_point(judge, req, read, decision, trace)):
        return receipt_performance(req, decision, trace)
    for attempt in range(int(bool(trace.get("repairs"))), 2):
        reason = ""
        if verdict:
            trace["review_ground"] = verdict.grounded
            trace["review_request"] = verdict.request
            # A new wording may fill an omission, never erase a conflicting
            # owner, answer or time window in the original proposal.
            if (not attempt and read.action == "none" and trace["preference_request"] == "choose"
                    and (verdict.roles != "aligned" or verdict.speech in ("owner", "time", "ooc")
                         or verdict.answers and set(verdict.answers) != set(read.select))):
                trace["gesture_confirmed"] = False
        # Choosing an item on personal history needs the same evidence as a
        # recall question, even when the actor treats it as a present request.
        if resolution.present_exchange(read, verdict, line, decision, trace["preference_request"]):
            decision.action, decision.reason = None, "present_exchange"
            read = read.model_copy(update={"action": "none", "recall": False})
        authorized_choice = read.action == "recommend" and trace["action_authorized"]
        if not read.recall and (authorized_choice or
                                (trace["preference_request"] == "choose" and verdict
                                 and verdict.request == "recommend" and not read.facts)):
            read = read.model_copy(update={"recall": True})
            scope = None
        # Freeze only after determining whether the action depends on memory.
        # Rewriting the dialogue alone cannot broaden the approved evidence.
        if scope is None:
            scope = resolution.EvidenceScope.resolve(book, packet["player"], read, verdict, source)
        if read.recall and resolution.authored_answer(packet["scene"], read, verdict, line, scope):
            if verdict.scene_id:
                trace["scene_source_verified"] = verdict.scene_id
            read = read.model_copy(update={"recall": False, "select": []})
        out_of_scope = binding and (not line or not verdict or not binding.accepts(line.refs)
                                    or not binding.accepts(verdict.answers))
        line = scope.bind(line, verdict)
        issue = "unsupported" if out_of_scope else checked_references(line, read, book, packet, scope)
        if (not issue and ambient and not handoff and base["initiative"]["invitation"] == "space"
                and (line.speech or line.move not in ("wait", "watch") or line.movement != "stay"
                     or line.task or decision.action)):
            # An independent reading of the most recent player's words can
            # narrow the choice. Silence itself can never grant or veto it.
            trace["space_conflict"] = True
            issue = "ooc"
        if not issue and perspective.contact(packet["scene"]) and line.move != "speak":
            issue = "missing"
        if not issue and scope.clarify and (line.refs or verdict.grounded != "unknown"):
            issue = "owner"
        if not issue and not scope.clarify and scope.required and not scope.required.issubset(line.refs):
            issue = "missing"
        if issue:
            if issue == "unsupported" and line:
                trace["delivery_fault"] = ("task" if line.task and line.task not in book.goals else
                                           "size" if not line.speech.strip() or len(line.speech) > 135 else "safety")
            trace.setdefault("reference_issues", []).append(dict(attempt=attempt, issue=issue))
        else:
            eligible = {} if scope.clarify else scope.allowed
            issue, reason = adjudication.speech_review_result(
                verdict, line, read, eligible,
                parent=resolution.confirmed_parent(book, read, decision) if not domains else "",
                initiative=ambient and not handoff)
            if (not attempt and reason == "unconfirmed_present_answer" and not ambient
                    and not decision.action and scope.can_unlink(read, source, line, verdict)):
                independent = await verify_unlinked(judge, base, line, trace)
                if independent:
                    line, verdict = independent
                    trace["verified_without_history"] = True
                    issue = reason = ""
            if (setting and not verdict.life and not line.refs and not verdict.answers
                    and verdict.grounded != "unknown"):
                issue, reason = "unsupported", "life_missing"
            if (not issue and verdict.life_keys and perspective.current_disclosure(source)
                    and not read.select and not read.recall and read.action == "none"
                    and not decision.action and decision.accepted and not scope.required
                    and not line.refs and not verdict.answers and not perspective.contact(packet["scene"])):
                # An authored passage can never back a response constrained
                # to the player's new facts. Do not pay for a second life audit.
                issue, reason = "unsupported", "life_outside_current"
                trace["current_scope"] = True
            if not issue:
                error = await life_history.verify(judge, audit, base, line, verdict, source, trace)
                if error:
                    verdict._life_error = error
                    issue, reason = "unsupported", error
            if questions:
                covered = answer_parts.complete(questions, verdict.answer_spans, line.speech)
                if (not covered and not issue and (verdict.answer_map is not None or verdict.answer_spans)
                        and trace.get("input_staged") and reactions.enabled()
                        and not trace.get("coverage_rebound") and deadline - perf_counter() > 1.):
                    # The whole-line vote passed. Resolve only its indexing
                    # error, never override an explicit refusal or a bad role.
                    trace["coverage_rebound"] = True
                    view = answer_parts.review_view(questions, perspective.speech_review(
                        base, line.model_dump(include=perspective.SPEECH_FIELDS)))
                    try:
                        checked = await asyncio.wait_for(
                            audit(judge, answer_parts.REBIND, view, answer_parts.Coverage,
                                  trace, "coverage_review_ms"),
                            min(2.5, max(0., deadline - perf_counter() - .5)))
                        covered = bool(checked.resolve(questions, line.speech))
                    except RECOVERY_ERRORS:
                        pass
                trace.setdefault("coverage_checks", []).append(covered)
                if not covered and not issue:
                    issue, reason = "missing", "answer_parts"
            if verdict.life or line.history or reason.startswith("life_"):
                trace["life_check"] = dict(cited=len(verdict.life_keys), declared=len(line.history),
                                           accepted=not issue, reason=reason)
            # Preserve both attempts without storing the player's words,
            # rejected dialogue, names, record handles or model reasoning.
            trace.setdefault("review_attempts", []).append(dict(
                issue=issue, reason=reason, ground=verdict.grounded,
                available=len(eligible), selected=len(read.select),
                cited=len(line.refs), answers=len(verdict.answers)))
            if not questions and not setting and adjudication.needs_stance_check(issue, verdict, line, read, eligible):
                checked = await check_abstention(judge, packet["player"], line, eligible, trace)
                if checked and checked != line.speech:
                    if (read.select or verdict.answers or verdict.execution or decision.action
                            or line.task or decision.links or scope.required or scope.clarify):
                        checked = ""
                    else:
                        line = line.model_copy(update=dict(speech=checked, movement="stay",
                                                           gesture="none", gaze="player"))
                        ticket = None
                trace["abstention_verified"] = bool(checked)
                issue = "" if checked else "unsupported"
        # Only after ordinary repair fails. A new line has no permission
        # to change evidence, execute actions, or reuse discarded audio.
        if (attempt and not questions and not setting and issue in ("unsupported", "missing") and line and verdict and not ambient
                and read.recall and not read.facts and read.event == "none"
                and not scope.clarify and not scope.blocked.intersection(line.refs)
                and read.action == "none" and not decision.action and not line.task and line.move == "speak"
                and verdict.roles == "aligned" and not verdict.execution and verdict.request == "none"
                and verdict.speech in ("ok", "unsupported", "missing")):
            revised = await reviewed_event(model, judge, packet, line, scope.allowed, trace, scope.required)
            if (revised and not checked_references(revised, read, book, packet, scope)
                    and scope.required.issubset(revised.refs) and not working.repeated(revised.speech, previous)):
                line, ticket, issue = revised, None, ""
        if binding and (out_of_scope or line and not binding.accepts(line.refs)
                        or binding.missing and verdict and verdict.grounded != "unknown"):
            issue = "unsupported"
        if not issue and (ambient or not read.recall) and line.speech and (
                norm(line.speech) == norm(packet["player"]) or working.repeated(line.speech, previous)):
            issue = "echo"
        if not issue:
            chosen = [book.handles[h] for h in line.refs]
            if scope.clarify:
                decision.action = None
                decision.reason = "ambiguous_owner"
                line = line.model_copy(update=dict(movement="stay", gaze="player"))
            else:
                read = await reconcile_gesture(judge, req, read, verdict, decision, chosen, trace)
                resolution.align_action(req, read, verdict, decision, chosen, trace)
            if decision.action and (source and source.presentation == "voice"
                                    or (read.recall or read.action == "recommend")
                                    and req.input.source in ("text", "asr")
                                    and (not source or source.presentation != "show")):
                decision.action = None
                trace["action_check"] = "no_independent_permission"
            action = decision.action
            execution = f"{action.type}@{action.target_id}" if action else ""
            if not verdict.execution or verdict.execution == execution:
                return commit_performance(req, packet, book, decision, line, ticket, trace)
            trace["execution_check"] = "conflict" if action else "no_action"
            issue = "premature"
        trace["speech_issue"] = issue
        if (not binding and not questions and issue == "unsupported" and trace["action_authorized"]
                and read.action in ("inspect", "point_at") and decision.action and source
                and (reason.startswith("life_") or reason in ("model_veto", "model_grounding"))):
            if (reason.startswith("life_") and not scope.required and not scope.clarify
                    and resolution.independent_inspection(
                        req, read, verdict, line, decision, source, permission=trace["preference_request"])):
                trace["action_check"] = "independent_inspection"
                return receipt_performance(req, decision, trace)
            if (read.action == "inspect" and source.presentation == "unspecified" and await authorize_named_inspection(
                    judge, req, read, decision, source, trace, line, verdict, rejected=True)):
                return receipt_performance(req, decision, trace)
        # A failed utterance is never a grant of authority. Only an already
        # agreed choice can proceed, and only the receipt can say what happened.
        if not binding and not questions and issue in ("unsupported", "missing", "premature") and line and not line.task:
            choice = None
            if not attempt:
                choice = resolution.ChoiceReceipt.prove(req, read, verdict, decision, scope, source, book, trace)
            if not choice and (not line.refs or line.refs == read.select):
                choice = await resolution.omitted_choice(
                    req, read, verdict, decision, scope, source, book, trace,
                    lambda text: gesture_intent(judge, text, trace))
            if choice:
                trace["action_check"] = "independent_choice"
                return receipt_performance(req, decision, trace, choice)
        if (not binding and not questions and issue == "premature" and trace["action_authorized"]
                and resolution.requires_receipt(req, read, verdict, line, decision)):
            # Ignore the whole performance, including its voice preview and
            # gestures. Only the independently authorized scene request survives.
            return receipt_performance(req, decision, trace)
        if (not attempt and life_history.can_reconstruct(source, read, verdict, reason, base["character"])
                and not domains.intersection({"feeling", "memory"})
                and not scope.required and (not scope.clarify and not read.select or source.owner == "character")
                and not decision.accepted and not decision.action and not decision.event and not decision.links
                and (issue in ("unsupported", "missing") or issue == "owner" and source.owner == "character")
                and reason != "life_denial"
                and line and verdict and verdict.roles == "aligned" and verdict.request == "none"):
            # Resolve each question from the authored material alone. A player's
            # assertion about the character never becomes a writing authority.
            prompts = [question for _, question in questions] or [packet["player"]]
            cutoff = min(perf_counter() + 5., deadline - 2.5)
            try:
                speech = await prepared_text(prepared, "setting", trace, cutoff)
                if speech is None:
                    speech = await asyncio.wait_for(
                        life_history.reconstruct(model, judge, audit, base, prompts, trace),
                        timeout=max(0., cutoff - perf_counter()))
            except asyncio.TimeoutError:
                trace["authored_rejection"] = "timeout"
                speech = ""
            if (speech and len(speech) <= 135 and acting.safe_text(speech)
                    and norm(speech) != norm(packet["player"]) and not working.repeated(speech, previous)):
                trace.update(repairs=1, authored_recovery=True)
                if questions:
                    trace.setdefault("coverage_checks", []).append(True)
                safe = line.model_copy(update=dict(speech=speech, refs=[], history=[], move="speak",
                                                    gesture="none", gaze="player", movement="stay"))
                return commit_performance(req, packet, book, input_only(decision), safe, None, trace)
        isolate = (setting and not questions and source.premise and not scope.required and not scope.clarify
                   and issue in ("unsupported", "missing") and line and not line.refs and not line.task
                   and verdict and not verdict.answers and not verdict.execution and verdict.request == "none"
                   and (attempt or reason in ("life_denial", "life_premise")))
        if isolate:
            correction = dict(base)
            perspective.limit_recall(correction, hide_premise=True)
            return await isolated_admission(core, judge, req, packet, correction, book, read,
                                            decision, scope, trace, line)
        if attempt:
            raise ValueError("review_" + issue)
        trace["repairs"] = 1
        if ambient and not handoff and "feedback" in base["continuity"]:
            # This is a fresh choice, not a response to a new player turn.
            # Foreground repair may clear dialogue or narrow to a room prop;
            # doing that here would also disable the initiative reviewer.
            correction = dict(base, evidence=scope.allowed,
                              objective=dict(reconsider=True, reason=issue),
                              revision=episodes.RECONSIDER_INITIATIVE)
            trace["initiative_reconsidered"] = True
            line, verdict, ticket = await reviewed_line(core, judge, correction, trace, reading, ticket, scope=source)
            continue
        correction = dict(base, evidence=scope.allowed,
                          objective=dict(period=read.period, day=read.day, event=decision.event,
                                         emotion=base["decision"]["emotion"], chosen=read.select, reason=issue),
                          revision="只用真實證據，沒依據就坦白不確定。不要照抄。換自然口氣接話。")
        if issue == "premature":
            correction.update(revision="動作尚未確認。只表達此刻意願，不要描述或宣稱任何操作。")
        if (issue in ("unsupported", "owner") and not read.recall and not read.select
                and not (verdict and verdict.answers)):
            # A failed inference in casual talk does not turn the exchange into a recall test.
            correction.update(evidence={}, earlier=[], continuity={}, recent=[],
                              revision="只回應對方這一句。說此刻的感受，或順著對方的話自然地問一個短問題。"
                                       "不猜對方的經歷、喜好、動機或眼前動作，不添加過去的事，refs=[]。")
        elif issue in ("time", "owner", "unsupported", "missing"):
            selected = read.select + (verdict.answers if verdict else [])
            if binding:
                # A guess about the wrong incident is not a constraint on
                # the rewrite. Do not remove owner or version exclusions.
                selected = [key for key in selected if key in binding.allowed]
                correction["objective"]["chosen"] = [key for key in selected if key in scope.allowed]
            requested = scope.repair(selected)
            correction.update(recent=[], earlier=[], evidence=requested,
                              revision="核對所問的人、屬性和時段，只有話題相似並不足夠。若直接回答事實，"
                                       "使用記錄的值；無對應證據只說自己不清楚，別斷言從未告知。")
        if (read.who == "self" and not read.recall and not read.select and not scope.required
                and not handoff and read.action == "none" and not decision.action
                and issue in ("missing", "unsupported", "echo") and decision.accepted):
            perspective.focus_disclosure(correction, base["recent"])
        elif not read.recall and issue in ("missing", "owner", "unsupported", "echo") and not scope.required:
            # Separate mutable player history from authored room canon. Do not
            # attach a pointing event as evidence of acquisition or ownership.
            details = [o for o in packet["scene"]["objects"] if o.get("background") or o.get("canon")]
            if details and not read.select and not (verdict and verdict.answers):
                correction.update(evidence={}, earlier=[], objective=dict(room=details),
                                  revision="按玩家本句的意圖重新回答。若問物品設定，直接從 canon、background 或 keepsake 中挑一件明確的事，用第一人稱回答。"
                                           "不要新增情節、地點、日期或推測玩家。若只是閒聊就順著聊當下的想法。refs=[]。")
        if not read.recall and not decision.action and (decision.event or decision.accepted):
            # A new disclosure must not be repaired from an unrelated older
            # incident, even if that incident is still emotionally salient.
            perspective.focus_disclosure(correction, base["recent"])
        if handoff:
            correction.update(revision="以寧是接收者。只回應玩家剛剛遞給你的物件，說一句感謝或此刻的感受，不推測動機、溫度、喜好，move=speak。")
        if trace.get("unsupported_premise") and not scope.required and not read.select:
            correction["evidence"] = {}
        if read.recall and not ambient and not scope.clarify and correction["evidence"]:
            agreed = verdict and set(read.select) == set(verdict.answers) == scope.required
            perspective.focus_recall(correction, scope.required if agreed else ())
            if reason == "unknown_with_references" and not scope.required and not verdict.answers:
                perspective.limit_partial_recall(correction)
        if read.recall and not correction["evidence"] and not ambient and not setting:
            perspective.limit_recall(correction, hide_premise=bool(trace.get("unsupported_premise")))
            trace["evidence_free_repair"] = True
            if (not questions and trace.get("unsupported_premise") and not scope.clarify and not scope.required
                    and not read.select and not read.facts and not read.link
                    and read.action == "none" and not decision.action
                    and not decision.event and not decision.accepted and not decision.links
                    and line and not line.refs and not line.task and verdict and not verdict.answers
                    and not verdict.execution and verdict.request == "none"):
                return await isolated_admission(core, judge, req, packet, correction, book, read,
                                                decision, scope, trace, line)
        if setting and not scope.required and not scope.clarify:
            perspective.focus_setting(correction, source.question)
        if scope.clarify:
            correction.update(continuity={}, recent=[], earlier=[], evidence={}, avoid_phrasing=[],
                              revision="有同名或歸屬不明。只問對方指的是哪一位或哪件物品。不要提供候選值、不要猜，refs=[]。")
        if not scope.clarify and not scope.required:
            correction = perspective.response_context(correction, read, decision, source)
            if trace.get("revision_context") and not decision.accepted:
                correction = perspective.social_context(correction)
            if correction.get("objective", {}).get("present_only") and domains == {"feeling"}:
                trace["state_only_repair"] = True
        answer_parts.revise(questions, correction)
        line, verdict, ticket = await reviewed_line(core, judge, correction, trace, reading, ticket, scope=source)
