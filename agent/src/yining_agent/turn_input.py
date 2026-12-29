"""Interpret and authorize a turn without owning dialogue delivery or animation."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from time import perf_counter

import httpx

from . import adjudication, episodes, input_wire, occurrence_review, perspective, reading_recovery
from . import resolution, semantic, version_review
from .adjudication import InputAudit
from .contracts import TurnRequest
from .memory.context import Directory
from .memory.continuations import (REPORT_SCOPE, confirm_report, corroborate, extend_report,
                                   pending_report, reconcile_reports, report_properties)
from .memory.journal import question_only
from .memory.proofs import keep_confirmed, needs_sentence_proof, outside_event, source_units, split_claims
from .memory.subjects import OWNER_SCOPE
from .model_request import request
from .providers import ChatProvider
from .review_stream import ReviewStream, finish


Audit = Callable[[ChatProvider, str, dict, type, dict, str], Awaitable]
RECOVERY_ERRORS = (ValueError, OSError, httpx.HTTPError, asyncio.TimeoutError)


def input_only(decision):
    """Retain approved input, never a failed draft, requested actuator or delivery."""
    mind = decision.mind
    if mind and mind.progress == "pursue":
        mind = mind.model_copy(update={"progress": "defer"})
    return replace(decision, mind=mind, direction=None, links=(), preview=None, action=None)


def _accounted(verdict, statuses, accepted, units):
    """Dependent details inherit their owner only from a confirmed binding.

    A merged experience is one verified excerpt, even if the reviewer used
    several citations or a supplementary extraction changed their order.
    """
    parts = {units[ref] for i, status in enumerate(statuses)
             if status == "confirmed" and (ref := verdict.citations.get(str(i))) in units}
    for item in accepted:
        if item.excerpt:
            parts.update(source_units(item.excerpt).values())
    return parts


@dataclass
class Confirmed:
    decision: semantic.Decision | None = None
    evidence: tuple = ()
    text: str = field(default="", repr=False)
    read_only: bool = False
    checkpoint: Callable[[], None] | None = field(default=None, repr=False)

    def observe(self, read, source):
        self.read_only = question_only(read, source, self.text)

    def retain(self, book, decision):
        """Checkpoint independent input before any optional assessment."""
        self.decision = input_only(decision)
        self.evidence = tuple(book.handles.values())
        if self.checkpoint:
            self.checkpoint()


async def recover_parent(judge, text, evidence, read, verdict, trace, *, audit: Audit):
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


async def reconcile(judge, reader, read, verdict, trace, *, audit: Audit):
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
        except RECOVERY_ERRORS:
            trace["relation_inconclusive"] = True
    if prior and any(row["event"] == read.event for row in prior.values()):
        # Confirming an event type alone cannot distinguish a new occurrence
        # from mentioning a previous one. Require new grounded evidence.
        fresh = bool(other and other.confirms(read, text) and adjudication.new_incident(other, text, prior))
        trace["distinct_incident"] = fresh
        if not fresh:
            verdict = verdict.model_copy(update=dict(event="none", parent="", mind=False, threat_review=None))
            corroborated = False
    read, verdict = await recover_parent(judge, text, reader["evidence"], read, verdict, trace, audit=audit)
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
    """Bind input checks to a turn, independent of the delivery transport.

    A deferred turn has a persistent input journal and may leave new facts
    for the background reviewer. Updates still require live authorization.
    """

    model: ChatProvider
    judge: ChatProvider
    reader: dict
    book: Directory
    req: TurnRequest
    notes: bool
    now: datetime
    audit: Audit
    deferred: bool

    def primary_view(self, packet, view):
        if version_review.eligible(view["candidate"], packet):
            return version_review.ChangeAudit, dict(view, source_units={})
        if occurrence_review.coordinates(view):
            return occurrence_review.OccurrenceAudit, view
        if self.notes and self.req.input.source in ("text", "asr"):
            return input_wire.inventory_view(self.judge, view)
        return InputAudit, view

    def check(self, trace, *, packet=None, observe=None):
        """Build an independent input review. Observers receive progress only."""
        if packet is None:
            packet = self.reader

        def evaluate(candidate):
            instruction = adjudication.INPUT
            schema = InputAudit
            view = perspective.input_review(packet, candidate)
            primary = (self.deferred and not packet.get("verify_sentence")
                       and not packet.get("verify_split") and not packet.get("citation_errors"))
            if primary:
                schema, view = self.primary_view(packet, view)
            if schema is version_review.ChangeAudit:
                instruction = version_review.PROMPT
            elif schema is occurrence_review.OccurrenceAudit:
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
            if view["candidate"].get("facts"):
                instruction += OWNER_SCOPE
            return self.audit(self.judge, instruction, view, schema, trace, "input_review_ms")
        return ReviewStream(perspective.INPUT_FIELDS, evaluate, aliases={"new_facts": "facts"},
                            observe=observe)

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
            proof = asyncio.create_task(self.audit(
                self.judge, adjudication.FACT_BINDINGS + REPORT_SCOPE,
                dict(player=text, source_units=units, properties=properties),
                adjudication.OccurrenceBinding, trace, "binding_review_ms"))
        elif pending and source and source.disclosures and read.who in ("self", "other"):
            # This blind vote cannot see the proposed owners. Run it beside
            # the normal review, only for a genuinely split assertion.
            proof = asyncio.create_task(self.audit(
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
        if self.deferred and read.facts and not override:
            text = self.reader["player"]
            candidate = read.model_dump(mode="json", include={"action", "facts"})
            schema, _ = self.primary_view(self.reader, dict(player=text, candidate=candidate,
                                                            source_units=source_units(text)))
            if schema is input_wire.InventoryAudit:
                # Reuse the exact original streaming projection. The reviewer
                # never saw these unlocatable claims, so it cannot have either
                # granted or vetoed them. Do not launch a separate owner vote.
                verdict = await review.resolve(read)
                if not isinstance(verdict, input_wire.InventoryAudit):
                    raise ValueError("inventory_contract")
                trace["unlocatable_claims"] = len(read.facts)
                clean = read.model_copy(update={"facts": []})
                return await self.verify(clean, verdict, trace, confirmed, deadline, source,
                                         passive=False, retryable=False, supplement=None)
        # The independent source reader knows about omissions before the
        # authority vote completes. Overlap only extraction, never a decision.
        gap = self.missing(source, read)
        retryable = bool(self.notes and self.reader["player"] and not trace.get("reading_retry_field")
                         and not trace.get("fact_list_recovered"))
        supplement = None
        if (self.deferred and not read.recall
                and read.action == "none" and all(f.operation == "add" and not f.previous
                and f.domain != "proposal" for f in read.facts)):
            # A missing addition cannot authorize a reaction or overwrite a
            # version. The durable worker may recover it after this turn.
            retryable = False
        # Wait for the version decision before speculating about a gap on
        # that timeline. Only a rejected change can require a second reading.
        revision = self.deferred and any(f.previous for f in read.facts)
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

    def missing(self, source, read, *, accounted=()):
        return bool(source and source.missing(read.facts, accounted=accounted) and not read.recall
                    and read.who in ("self", "other") and not semantic.AMBIGUOUS.search(self.reader["player"]))

    async def verify(self, read, verdict, trace, confirmed, deadline, source, passive, retryable, supplement):
        # Independent raw-input authority can narrow a request, never grant one.
        if source and source.presentation == "voice":
            verdict = verdict.model_copy(update=dict(action=False, preference_request="decline"))
        proposed = (read.event, read.link)
        read, verdict, corroborated = await reconcile(self.judge, self.reader, read, verdict, trace, audit=self.audit)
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
        text = self.reader["player"]
        units = source_units(text)
        accounted = _accounted(verdict, trace["claims"], decision.accepted, units)
        missing = self.missing(source, read, accounted=accounted)
        if isinstance(verdict, version_review.ChangeAudit):
            # A named refusal cannot be overridden by a second extraction.
            # Only complete coverage and a successful version write close a gap.
            trace["version_review"] = bool(decision.accepted)
            retryable = False
            if decision.accepted and verdict.whole_source and verdict.coverage:
                missing = False
        if missing:
            trace["source_gap"] = True
        omitted = verdict.has_omission(text) and outside_event(verdict.omission, event_quote)
        if self.deferred and isinstance(verdict, input_wire.InventoryAudit):
            # Never trade an independent observation for a narrower candidate.
            # A disagreement goes through fresh extraction on the original words.
            observed = {part for span in source.disclosures
                        for part in source_units(span).values()} if source else set()
            pending = [key for key, clause in units.items()
                       if (key in verdict._gaps or clause in observed) and outside_event(clause, event_quote)]
            if pending:
                omitted, retryable = True, False
                trace["incomplete_bindings"] = pending
                if (not event_quote and not (source and source.continuations)
                        and verdict._positions and not read.facts
                        and tuple(pending) == verdict._gaps):
                    trace["binding_candidates"] = verdict._positions
        # Checkpoint binding restrictions before optional appraisal or speech
        # can be interrupted. A restarted worker must still prove each owner.
        confirmed.retain(self.book, decision)
        # Establish the authority of this event and any other input first.
        # A cancelled or failed optional assessment must not erase the event.
        rejected = trace.get("affect_status") in ("review_rejected", "invalid_perspective", "missing_fields")
        if decision.event in adjudication.SIGNIFICANT and (changed or rejected):
            trace["affect_retry_reason"] = "reclassified" if changed else trace["affect_status"]
            read = await self.reappraise(read, decision, verdict, trace, deadline, corroborated)
            confirmed.retain(self.book, decision)
        incomplete = (missing or uncertain_facts or omitted or trace.get("invalid_claims")
                      or any(s in gaps for s in trace["claims"]))
        if incomplete and trace.get("report_binding") in ("rejected", "unavailable"):
            # A supplementary extraction cannot override a veto or invent
            # a missing vote for either half of the same occurrence.
            trace.update(coverage_failure="report_unconfirmed", incomplete_input=True)
            return read, decision
        if (missing and not omitted and self.deferred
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
            confirmed.retain(self.book, decision)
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
            result = await request(self.model, reading_recovery.reassess("confirmed_event"),
                                   packet, 260, stage="affect_repair")
            revised = reading_recovery.merge_affect(clean.model_dump_json(), result, trace)
            # No reuse of the original vote, event label, corrected score or
            # authority. Verify the new candidate from the same raw source.
            async with self.check(trace) as retry:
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
                raw = await request(self.model, episodes.READ + reading_recovery.FACTS_ONLY,
                                    packet, 430, stage="fact_repair")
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
            vote = await self.audit(self.judge, prompt, evidence, schema, trace, "binding_review_ms")
            checked = vote.bind(revised.facts, packet["player"])
            if schema is adjudication.FactBindings and not event_quote:
                checked = reconcile_reports(read, initial, revised, checked, vote.rows,
                                            packet["source_units"], packet["player"])
        else:
            async with self.check(trace, packet=packet) as retry:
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
        accounted = _accounted(checked, details["claims"], correction.accepted, packet["source_units"])
        if (any(item not in ("confirmed", "relationship", "merged") for item in details["claims"])
                or source and source.missing(revised.facts, accounted=accounted)):
            trace.update(coverage_failure="partial", incomplete_input=True)
            return
        trace["coverage_recovered"] = True
        trace.pop("incomplete_input", None)
