"""One source observation per turn and an independent review of each speech draft."""
import asyncio
from time import perf_counter

from . import answer_plan, event_scope, perspective, semantic
from .memory.facts import addition_eligible
from .memory.proofs import covered_additions, source_units
from .model_request import is_overloaded
from .review_stream import finish
from .stream_audit import DraftAudit


def may_answer_in_parts(mode, reader, scene):
    """Semantic eligibility is independent of TTS availability and streaming."""
    return (mode == "FullSystem" and scene["source"] in ("text", "asr")
            and not perspective.contact(scene) and not reader.get("pointing")
            and not scene.get("handoff") and not semantic.INSTRUCTION.search(reader["player"])
            and not semantic.FORBIDDEN.search(reader["player"]))


def isolated_gap(binding, source):
    """Only a pure recall request can be answered by uncertainty alone."""
    return (binding and binding.missing and not source.disclosures and source.presentation != "show"
            and len(source.questions) == 1 and source.questions[0][0] == "memory")


def direct_additions(read, text):
    """Each clause has one explicit owner and one new value. No inferred links."""
    if (not read.facts or read.who not in ("self", "other") or read.confidence < .88
            or read.recall or read.select or read.event != "none" or read.link
            or read.action != "none" or read.target or read.page != "none"
            or read.plan[0] != "none" or read.plan_execution or read.affection_target != "none"
            or semantic.INSTRUCTION.search(text) or semantic.FORBIDDEN.search(text)):
        return False
    clauses = source_units(text)
    return len(clauses) == len(read.facts) and all(
        addition_eligible(f) and f.subject in clause and f.value in clause
        for f, clause in zip(read.facts, clauses.values())
    )


class TurnReview:
    """The source reader sees the player, never a rejected draft.

    A combined early speech vote can only stand in for a read-only observation.
    State changes require independent input evidence. Cancelling the speech critic
    must not cancel that reading or let a later draft inherit the old vote.
    """

    def __init__(self, model, judge, book, reader, trace, deadline, *, read_source,
                 review_reply, allow_parts, first=None):
        self.model = model
        self.judge = judge
        self.book = book
        self.reader = reader
        self.trace = trace
        self.deadline = deadline
        self.read_source = read_source
        self.review_reply = review_reply
        self.allow_parts = allow_parts
        self.first = first
        self.blind = None
        self.observer = None
        self.revisions = []
        self.pipeline = DraftAudit(self.check, trace)

    def blind_source(self):
        if self.blind is None:
            self.blind = asyncio.create_task(self.read_source(
                self.judge, self.reader["player"], self.trace, self.reader["recent"]))
        return self.blind

    def start(self, reading):
        if not self.first:
            self.observer = self.blind_source()
            return

        def complete(task):
            if task.cancelled() or (task.exception() and is_overloaded(task.exception())):
                # Unblock observers without sending another request when
                # the parent was refused before the speech header arrived.
                if not self.first.ready.is_set():
                    self.observer.cancel()
            self.first.finish()

        reading.add_done_callback(complete)
        # Punctuation can prefetch a request but never establish a permission.
        if any(mark in self.reader["player"] for mark in ("?", "？")):
            self.blind_source()
        self.observer = asyncio.create_task(self.first.observe(self.judge, self.trace, self.blind_source))

    def restrict(self, read):
        if self.first:
            self.first.restrict(read)
            if self.first.opening.closed or (read.facts and not direct_additions(read, self.reader["player"])):
                self.blind_source()

    async def input_source(self, read, review=None):
        source = await self.observer
        if not self.first or not self.first.needs_blind(read, source):
            return source
        text = self.reader["player"]
        if (self.blind is None and self.first.current() and self.first.immediate
                and self.first.vote.independent and source.presentation == "voice"
                and review is not None and review.matches(read)
                and direct_additions(read, text)):
            # This is the exact task InputLane will consume. Only its grounded
            # citations can make a second search for omitted clauses redundant.
            verdict = await review.task
            if covered_additions(read.facts, text, verdict):
                self.trace["input_source"] = "verified_units"
                return source
        self.trace["blind_input_review"] = True
        return await self.blind_source()

    def part_scope(self, source, view):
        """Use identical evidence rules before and after the critic starts."""
        if not self.allow_parts or not source:
            return None
        if len(source.questions) == 1 and (not self.book.handles
                                          or isolated_gap(event_scope.bind(self.book, source), source)):
            return None
        return answer_plan.scope_for(self.judge, source, self.book, view, self.trace)

    async def check(self, passive, view):
        source = await asyncio.shield(self.observer)
        if self.trace.get("coverage_unverified"):
            self.trace["skipped_unusable_review"] = True
            return None
        first = self.first if not passive else None
        if first and (combined := first.reuse(view)):
            return combined
        if not passive and (plan := self.part_scope(source, view)):
            vote = await answer_plan.review(self.judge, plan, view, self.trace)
            if vote is not None:
                if first:
                    first.opening.reviewed(view["以寧草稿"], vote, source)
                task = vote.prepare(self.model, self.judge, view, self.trace,
                                    min(6., self.deadline - perf_counter() - 2.))
                if task:
                    self.revisions.append(task)
                return vote
        restricted = perspective.review_sources(view, source)
        if binding := event_scope.bind(self.book, source):
            restricted = binding.restrict(restricted)
        vote = await self.review_reply(self.judge, restricted, source.questions if source else (),
                                       self.trace, passive=passive, opening=bool(first))
        if first:
            first.opening.reviewed(restricted["以寧草稿"], vote, source)
        return vote

    async def read_only_reply(self, voice, source, read, draft, previous, *, limited, confirmed_question):
        """An input failure can never turn a draft or a partial review into speech."""
        if (not self.allow_parts or not source or not source.questions or source.disclosures
                or source.presentation == "show" or not draft or voice is None or voice.cancelled()):
            return None
        if limited and (not confirmed_question or not voice.done() or voice.exception() is not None):
            return None
        if not answer_plan.eligible(read, semantic.Decision(), draft, self.trace):
            return None
        candidate, vote, ticket = await voice
        if (candidate == draft and isinstance(vote, answer_plan.Audit)
                and vote.records(candidate, self.book) is not None
                and vote.complete_candidate(candidate, self.reader["player"], previous)):
            return candidate, ticket
        return None

    async def abandon_draft(self):
        await self.pipeline.reset()
        await finish(*self.revisions)
        self.revisions.clear()

    async def close(self):
        if self.first:
            self.first.opening.closed = True
        await self.abandon_draft()
        await finish(*(t for t in (self.observer, self.blind) if t))
