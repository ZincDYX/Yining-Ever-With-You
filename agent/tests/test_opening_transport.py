"""Exercise the negotiated wire order independently of model scheduling."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from yining_agent import live, reactions
from yining_agent.contracts import TurnPlan


def plan(turn_id="t"):
    return TurnPlan(turn_id=turn_id, plan_id="answer", world_revision=3, provider="chat:test",
                    expression=dict(preset="happy", weight=.6, transition_seconds=.3),
                    gesture="nod", gaze=dict(kind="player"), speech_style=dict(tone="gentle", rate=1),
                    actions=[], speech_before="我想聽你說。", memory_refs=[], follow_up_policy="none")


@pytest.mark.parametrize("cue", ["before", "late", "absent"])
@pytest.mark.parametrize("immediate", [False, True])
def test_opening_does_not_wait_for_commit_and_matches_the_final_plan(monkeypatch, cue, immediate):
    async def run():
        committed = asyncio.Event()
        release = asyncio.Event()
        if immediate:
            release.set()

        async def deliver(core, req):
            assert reactions.enabled() and reactions.published() is None
            signal = reactions.opening_signal()
            assert not signal.done()
            draft = plan()
            if cue == "before":
                reactions.offer(["happy", .6, "away"], {})
            assert reactions.publish(draft)
            assert signal.done() and reactions.published() == draft
            if cue == "late":
                reactions.offer(["happy", .6, "away"], {})
            draft.expression.weight = .1
            reactions.published().memory_refs.append("other")
            assert not reactions.publish(draft)
            await release.wait()
            committed.set()
            return reactions.published(), None

        monkeypatch.setattr(live, "delivery", deliver)
        _, frames = await asyncio.wait_for(reactions.delivery(None, SimpleNamespace(turn_id="t")), 1)
        assert not reactions.enabled() and reactions.opening_signal() is None
        assert reactions.published() is None and not reactions.publish(plan())
        if cue == "before":
            assert json.loads(await anext(frames))["type"] == "reaction"
        first = await asyncio.wait_for(anext(frames), 1)
        assert first == plan().model_dump_json() + "\n"
        assert committed.is_set() == immediate
        release.set()
        assert [frame async for frame in frames] == [first]
        assert committed.is_set()

    asyncio.run(run())


def test_ineligible_openings_leave_the_original_nonstream_response(monkeypatch):
    async def deliver(core, req):
        for change in [dict(turn_id="other"), dict(provider="fallback:timeout"),
                       dict(speech_before="  "), dict(initiative="watch"), dict(movement="follow"),
                       dict(follow_up_policy="on_result"), dict(actions=[object()])]:
            assert not reactions.publish(plan().model_copy(update=change))
        assert reactions.published() is None
        return plan(), None

    monkeypatch.setattr(live, "delivery", deliver)
    assert asyncio.run(reactions.delivery(None, SimpleNamespace(turn_id="t"))) == (plan(), None)


@pytest.mark.parametrize("disconnect", ["before_first", "after_reaction", "after_opening", "reading_final"])
def test_disconnect_cancels_owned_work(monkeypatch, disconnect):
    async def run():
        closed = asyncio.Event()

        async def deliver(core, req):
            try:
                if disconnect == "after_reaction":
                    reactions.offer(["happy", .6, "away"], {})
                else:
                    assert reactions.publish(plan())
                await asyncio.Event().wait()
            finally:
                closed.set()

        monkeypatch.setattr(live, "delivery", deliver)
        _, frames = await reactions.delivery(None, SimpleNamespace(turn_id="t"))
        if disconnect != "before_first":
            assert await anext(frames)
        if disconnect == "reading_final":
            read = asyncio.create_task(anext(frames))
            await asyncio.sleep(0)
            read.cancel()
            with pytest.raises(asyncio.CancelledError):
                await read
        else:
            await frames.aclose()
        assert closed.is_set()

    asyncio.run(asyncio.wait_for(run(), 2))


def test_error_before_first_frame_remains_an_http_error(monkeypatch):
    async def deliver(core, req):
        assert reactions.publish(plan())
        raise RuntimeError("lost turn")

    monkeypatch.setattr(live, "delivery", deliver)
    with pytest.raises(RuntimeError, match="lost turn"):
        asyncio.run(reactions.delivery(None, SimpleNamespace(turn_id="t")))


def test_error_after_opening_never_acknowledges_a_commit(monkeypatch):
    async def run():
        gate = asyncio.Event()

        async def deliver(core, req):
            assert reactions.publish(plan())
            await gate.wait()
            raise RuntimeError("lost turn")

        monkeypatch.setattr(live, "delivery", deliver)
        _, frames = await reactions.delivery(None, SimpleNamespace(turn_id="t"))
        assert json.loads(await anext(frames))["plan_id"] == "answer"
        gate.set()
        with pytest.raises(RuntimeError, match="lost turn"):
            await anext(frames)

    asyncio.run(asyncio.wait_for(run(), 2))


@pytest.mark.parametrize("changed", [dict(plan_id="other"), dict(speech_before="改寫了。"),
                                     dict(memory_refs=["x"]), dict(gesture="wave")])
def test_incompatible_commit_cannot_replace_or_extend_opening(monkeypatch, changed):
    async def run():
        commit = asyncio.Event()

        async def deliver(core, req):
            assert reactions.publish(plan())
            await commit.wait()
            return plan().model_copy(update=changed), None

        monkeypatch.setattr(live, "delivery", deliver)
        _, frames = await reactions.delivery(None, SimpleNamespace(turn_id="t"))
        assert json.loads(await anext(frames))["plan_id"] == "answer"
        commit.set()
        with pytest.raises(ValueError, match="committed plan differs"):
            await anext(frames)

    asyncio.run(asyncio.wait_for(run(), 2))


def test_no_publication_preserves_legacy_extensions_after_cue(monkeypatch):
    async def run():
        commit = asyncio.Event()

        async def original():
            yield "opening\n"
            yield "extension\n"

        async def deliver(core, req):
            reactions.offer(["sad", .8, "player"], {})
            await commit.wait()
            return plan(), original()

        monkeypatch.setattr(live, "delivery", deliver)
        _, frames = await reactions.delivery(None, SimpleNamespace(turn_id="t"))
        assert json.loads(await anext(frames))["type"] == "reaction"
        commit.set()
        assert [frame async for frame in frames] == ["opening\n", "extension\n"]

    asyncio.run(asyncio.wait_for(run(), 2))
