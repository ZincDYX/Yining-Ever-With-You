"""Scheduling and authority at the interface between review and playback."""
import asyncio
from time import perf_counter
from types import SimpleNamespace

import pytest

from test_answer_plan import case, draft
from yining_agent import answer_plan
from yining_agent.reply_recovery import ReplyRecovery
from yining_agent.turn_review import TurnReview, may_answer_in_parts


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("origin", ["text", "asr"])
def test_same_per_question_evidence_with_or_without_audio(monkeypatch, stream, origin):
    async def run():
        plan, data, expected = case()
        view = dict(data, 以寧草稿=draft(expected).model_dump())
        reader = dict(player=data["玩家原話"], recent=[])
        source = SimpleNamespace(questions=[(p.kind, p.span) for p in plan.parts],
                                 targets=[object()] * len(plan.parts), presentation="unspecified",
                                 premise="", disclosures=[], continuations=[])
        reads, audits, releases = [], [], []

        async def observe(*args):
            reads.append(args)
            return source

        async def check(model, prompt, packet, schema, stage):
            audits.append(packet)
            return expected

        async def observe_early(judge, trace, fallback):
            return await fallback()

        def forbidden(*args, **kwargs):
            pytest.fail("a verified answer should not trigger another whole-line review")

        monkeypatch.setattr(answer_plan.question_evidence, "resolve", lambda *_: plan)
        monkeypatch.setattr(answer_plan, "_ask", check)
        first = None
        if stream:
            first = SimpleNamespace(observe=observe_early, finish=lambda *_: None, reuse=lambda _: None,
                                    opening=SimpleNamespace(reviewed=lambda *args: releases.append(args)))
        judge = SimpleNamespace(live_format="json_schema")
        allow = may_answer_in_parts("FullSystem", reader, dict(source=origin))
        trace = {}
        session = TurnReview(judge, judge, SimpleNamespace(handles=data["evidence"]), reader,
                             trace, perf_counter() + 10, read_source=observe,
                             review_reply=forbidden, allow_parts=allow, first=first)
        parent = asyncio.create_task(asyncio.sleep(0))
        session.start(parent)
        session.pipeline.offer(False, view)
        vote = await session.pipeline.resolve(False, view)
        assert vote.complete_candidate(draft(expected), reader["player"], [])
        assert trace["answer_items"] == ["memory", "memory", "feeling"]
        assert len(reads) == len(audits) == 1
        assert set(audits[0]["evidence"]) == {"e0", "e1"}
        assert len(releases) == int(stream)
        await parent
        await session.close()

    asyncio.run(run())


@pytest.mark.parametrize("mode,source,point,handoff", [
    ("NoMemory", "text", None, None), ("FullSystem", "ambient", None, None),
    ("FullSystem", "text", "chair", None), ("FullSystem", "asr", None, "cup"),
])
def test_scene_effects_do_not_gain_permission_from_independent_coverage(mode, source, point, handoff):
    assert not may_answer_in_parts(mode, dict(player="要一起吗？", pointing=point),
                                   dict(source=source, handoff=handoff))


def test_cancelled_draft_cannot_cancel_the_shared_observer():
    async def run():
        ready, resume = asyncio.Event(), asyncio.Event()
        source = object()
        reads = []

        async def observe(*args):
            reads.append(args)
            ready.set()
            await resume.wait()
            return source

        session = TurnReview(None, None, None, dict(player="好啊", recent=[]), {}, perf_counter() + 10,
                             read_source=observe, review_reply=None, allow_parts=False)
        session.start(None)
        session.pipeline.offer(False, {})
        await ready.wait()
        unused_repair = asyncio.create_task(asyncio.sleep(60))
        session.revisions.append(unused_repair)
        await session.abandon_draft()
        assert unused_repair.cancelled() and not session.revisions
        resume.set()
        assert await session.input_source(None) is source
        assert await session.blind_source() is source
        assert len(reads) == 1
        await session.close()

    asyncio.run(run())


@pytest.mark.parametrize("outcome", [None, "verified", "error"])
def test_single_revision_and_single_fallback_even_if_awaited_after_cancellation(outcome):
    async def run():
        entered, resume = asyncio.Event(), asyncio.Event()
        starts = []

        async def generate(accept):
            starts.append(True)
            entered.set()
            await resume.wait()
            if outcome == "error":
                raise ValueError("invalid_judgment")
            return outcome

        trace = {}
        budget = ReplyRecovery(perf_counter() + 10, generate, trace)
        assert budget.reserve("rebind")
        assert not budget.reserve("performance")
        waiter = asyncio.create_task(budget.uncertainty())
        await entered.wait()
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        resume.set()
        for _ in range(2):
            if outcome == "error":
                with pytest.raises(ValueError):
                    await budget.uncertainty()
            else:
                assert await budget.uncertainty() == outcome
        await budget.close()
        assert len(starts) == 1
        assert trace["reply_revision"] == "rebind"

    asyncio.run(run())



@pytest.mark.parametrize("change", ["ok", "pending", "unconfirmed", "altered", "expired", "omitted", "rejected"])
def test_rate_refusal_can_only_keep_already_verified_unmodified_read_only_speech(change):
    async def run():
        plan, data, check = case()
        line = draft(check)
        if change == "rejected":
            check.whole = False
        vote = answer_plan.evaluate(plan, data, check, line.model_dump())
        handles = {k: SimpleNamespace(expires_at=None) for k in data["evidence"]}
        if change == "expired":
            handles["e0"].expires_at = 1
        if change == "omitted":
            del handles["e0"]
        req = SimpleNamespace(who="question", facts=[], event="none", action="none", page="none",
                              plan=["none"], plan_execution=False, target="", link="", day=0)
        source = SimpleNamespace(questions=[(p.kind, p.span) for p in plan.parts],
                                 disclosures=[], presentation="unspecified")
        session = TurnReview(None, None, SimpleNamespace(handles=handles),
                             dict(player=data["玩家原話"]), {}, perf_counter() + 10,
                             read_source=None, review_reply=None, allow_parts=True)
        voice = asyncio.get_running_loop().create_future()
        if change != "pending":
            candidate = line.model_copy(update={"speech": "还想听吗？"}) if change == "altered" else line
            voice.set_result((candidate, vote, None))
        choice = await asyncio.wait_for(session.read_only_reply(
            voice, source, req, line, [], limited=True, confirmed_question=change != "unconfirmed"), .5)
        assert choice == ((line, None) if change == "ok" else None)
        if change == "pending":
            assert not voice.done()
            voice.cancel()
        await session.close()

    asyncio.run(run())


def test_biography_reconstruction_is_never_replayed_or_transferred():
    async def run():
        calls = []

        async def reject():
            calls.append(True)
            return ""

        budget = ReplyRecovery(perf_counter() + 10, None, {})
        assert await budget.authored(["a", "b"], reject) == ""
        assert await budget.authored(["a", "b"], reject) == ""
        assert await budget.authored(["b", "a"], reject) is None
        assert len(calls) == 1
        await budget.close()

    asyncio.run(run())
