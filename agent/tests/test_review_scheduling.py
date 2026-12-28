"""Schedule a speculative vote without making it a second decision."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_episodes import app, ask, memories
from test_turn_proposal import plain
from yining_agent import adjudication, episode_flow, episodes, reading_recovery
from yining_agent.review_stream import ReviewStream, finish
from yining_agent.turn_proposal import PASSIVE


@pytest.mark.parametrize("approved", [True, False])
def test_missing_fact_list_uses_one_scoped_read_and_the_normal_authority(approved):
    with app() as (client, model):
        model.source_vote = dict(owner="player", presentation="unspecified", disclosures=["u0"])
        model.secondary = dict(citations={"0": "u0"}, subjects={"0": "我"}, direct=[0])
        seen = []
        complete = model._complete

        async def check(job):
            system = job["messages"][0]["content"]
            if system.endswith(reading_recovery.FACTS_ONLY):
                seen.append("facts")
                return json.dumps(dict(who="self", confidence=.96, new_facts=model.input["facts"]))
            if system.startswith(episodes.JOINT):
                seen.append("joint")
                return json.dumps({k: v for k, v in model.input.items() if k != "facts"})
            return await complete(job)

        model._complete = check
        phrase = "聽起來好可愛。"
        trace, frames, _ = ask(client, model, "我養的兔子叫棉花。", approved=approved,
                               facts=[("我", "寵物名", "棉花", "add", "")], update=plain(phrase))
        assert seen == ["joint", "facts"] and trace.get("fact_list_recovered")
        # An independent veto must still invalidate a performance which
        # relied on the rejected disclosure.
        assert (frames[-1]["speech_before"] == phrase) == approved
        assert bool(trace.get("fact_results")) == approved


@pytest.mark.parametrize("field,value", [
    ("who", "other"), ("event", "breakup"), ("delivery", {}), ("new_facts", None), ("action", "inspect"),
])
def test_fact_patch_cannot_reroll_the_original_proposal(field, value):
    draft = reading_recovery.without_missing_list(json.dumps(
        dict(who="self", confidence=.9, recall=False, event="none", **plain("你繼續說。"))))
    patch = dict(who="self", confidence=.99, new_facts=[])
    restored = reading_recovery.restore_list(draft, json.dumps(patch))
    assert restored.confidence == .9 and restored.event == draft.event
    patch[field] = value
    with pytest.raises(ValueError):
        reading_recovery.restore_list(draft, json.dumps(patch))


def test_question_checks_overlap_without_waiting_for_a_joint_vote():
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        model.source_vote = dict(owner="unclear", presentation="unspecified",
                                 questions=[["feeling", "你现在心情如何"]])
        complete = model._complete
        input_started, speech_started = asyncio.Event(), asyncio.Event()

        async def check(job):
            system = job["messages"][0]["content"]
            if system.startswith(episodes.BOUNDARY + adjudication.INPUT):
                input_started.set()
                await asyncio.wait_for(speech_started.wait(), 2)
            if system.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                assert PASSIVE not in system
                speech_started.set()
                await asyncio.wait_for(input_started.wait(), 2)
            return await complete(job)

        model._complete = check
        trace, frames, _ = ask(client, model, "你现在心情如何？", who="question",
                               update=plain("心裡還有一點亂。", listen=["sad", .3, "away"]))
        assert not trace["error"] and not trace["repairs"]
        assert speech_started.is_set() and input_started.is_set()
        assert trace["reviews_joined_ms"] >= trace["input_ready_ms"] > 0
        assert frames[-1]["plan"]["speech_before"] == "心裡還有一點亂。"


@pytest.mark.parametrize("room", [None, False, True, [], 0, {}])
def test_null_room_observation_cannot_authorize_anything(room):
    fields = dict(event="none", approved=[], coverage=True, mind=True, action=False, room_question=room)
    if room is None or room is False:
        vote = adjudication.InputAudit(**fields)
        assert not vote.action and not vote.room_question
    else:
        with pytest.raises(ValueError):
            adjudication.InputAudit(**fields)


@pytest.mark.parametrize("delay,accepted,retry", [
    (False, True, False), (True, True, False), (True, False, False), (True, False, True),
])
def test_combined_vote_has_priority_and_fallback_runs_once(monkeypatch, delay, accepted, retry):
    if delay:
        monkeypatch.setattr(episode_flow, "PASSIVE_GRACE_SECONDS", .005)
    with app() as (client, model):
        ready = asyncio.Event()
        independent = []
        joint = []
        complete = model._complete

        async def check(job):
            system = job["messages"][0]["content"]
            if system.startswith(episodes.BOUNDARY + adjudication.INPUT):
                independent.append(job)
                answer = await complete(job)
                ready.set()
                return answer
            if PASSIVE in system:
                joint.append(job)
                if delay:
                    await asyncio.wait_for(ready.wait(), .8)
                if retry and len(joint) == 1:
                    return "{}"
                return json.dumps(dict(personal="none", roles="aligned", grounded="present", speech="ok",
                                       answers=[], life=[], passive=accepted, coherent=True))
            return await complete(job)

        # A speculative independent vote that finishes first can disagree.
        if accepted:
            model.secondary = {"mind": False}
        model._complete = check
        message = "嗯，安安靜靜的也很好。"
        trace, frames, _ = ask(client, model, "我想再聽一會風聲。", update=plain(message))
        assert not trace["error"] and trace["audit_mode"] == ("passive" if accepted else "independent")
        assert bool(trace.get("input_review_overlap")) is delay
        assert len(independent) == int(delay) and len(joint) == 1 + int(retry)
        assert frames[-1]["speech_before"] == message and not frames[-1]["actions"]
        assert not [m for m in memories(client) if m["kind"] != "reflection"]


def test_failed_joint_vote_cannot_approve_the_draft_or_repeat_input(monkeypatch):
    monkeypatch.setattr(episode_flow, "PASSIVE_GRACE_SECONDS", .005)
    with app() as (client, model):
        input_ready = asyncio.Event()
        calls = []
        complete = model._complete

        async def check(job):
            system = job["messages"][0]["content"]
            if PASSIVE in system:
                calls.append("combined")
                await asyncio.wait_for(input_ready.wait(), .8)
                return "{}"
            if system.startswith(episodes.BOUNDARY + adjudication.INPUT):
                calls.append("input")
                input_ready.set()
            if system.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                calls.append("replacement")
            return await complete(job)

        model._complete = check
        new = "那就坐一會吧。"
        trace, frames, _ = ask(client, model, "我想坐著休息一會。", update=plain("先出去走走吧。"), spoken=new)
        assert not trace["error"] and trace["audit_mode"] == "independent"
        assert calls == ["combined", "input", "combined", "replacement"]
        assert frames[-1]["speech_before"] == new and not frames[-1]["actions"]


@pytest.mark.parametrize("cancel_turn", [True, False])
def test_pending_input_is_drained_after_cancellation_or_passive_success(monkeypatch, cancel_turn):
    monkeypatch.setattr(episode_flow, "PASSIVE_GRACE_SECONDS", .005)

    async def run():
        started, ended = asyncio.Event(), asyncio.Event()
        read = SimpleNamespace(model_dump=lambda mode: {"event": "none"})

        async def check(candidate):
            assert candidate == {"event": "none"}
            started.set()
            try:
                await asyncio.Future()
            finally:
                ended.set()

        async def combined():
            await started.wait()
            if cancel_turn:
                await asyncio.Future()
            return None, episode_flow.PassiveCheck(roles="aligned", grounded="present", speech="ok",
                                                   answers=[], life=[], passive=True, coherent=True), None

        async def run_turn():
            async with ReviewStream({"event"}, check) as stream:
                voice = asyncio.create_task(combined())
                try:
                    result = await episode_flow._passive_vote(voice, stream, read, {})
                    assert result and ended.is_set()
                finally:
                    await finish(voice)

        turn = asyncio.create_task(run_turn())
        await asyncio.wait_for(started.wait(), .8)
        if cancel_turn:
            turn.cancel()
            with pytest.raises(asyncio.CancelledError):
                await turn
        else:
            await asyncio.wait_for(turn, .8)
        assert ended.is_set()

    asyncio.run(run())


def test_recalled_fact_cancels_stale_draft_but_verifies_replacement():
    with app() as (client, model):
        store = client.app.state.core.store
        with store.transaction() as db:
            store.learn(db, "case", "earlier", "taste", "我喜歡烏龍茶")
        model.secondary = {"mind": False}
        old, new = "我記得，是果汁。", "你說的是烏龍茶。"
        update = {**plain(old), "reliability": 1}
        update["delivery"]["refs"] = ["e0"]
        complete = model._complete
        first = asyncio.Event()
        calls = []

        async def check(job):
            system = job["messages"][0]["content"]
            if system.startswith(episodes.BOUNDARY + adjudication.INPUT):
                await asyncio.wait_for(first.wait(), .8)
            if system.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                phrase = json.loads(job["messages"][-1]["content"])["以寧草稿"]["speech"]
                calls.append(phrase)
                if phrase == old:
                    first.set()
                    await asyncio.sleep(1)
            return await complete(job)

        model._complete = check
        trace, frames, _ = ask(client, model, "我喜歡哪種茶？", who="question", recall=True,
                               grounded="memory", refs=["e0"], update=update, spoken=new)
        assert trace["obsolete_audit_cancelled"] and trace["consistency"] == "rebind"
        assert calls == [old, new] and not trace["error"]
        assert frames[-1]["speech_before"] == new and frames[-1]["memory_refs"]


def test_empty_recall_still_requires_its_readonly_vote():
    read = SimpleNamespace(who="question", recall=True, facts=[], action="none")
    decision = SimpleNamespace(accepted=[], links=[], action=None, event=None)
    source = SimpleNamespace(question="other", presentation="voice", questions=[("memory", "前一天呢？")])
    args = SimpleNamespace(handles={}), source, read, decision
    assert episode_flow._may_need_empty_lookup(*args, {})
    assert not episode_flow.empty_lookup(*args, None, {})
    assert episode_flow.empty_lookup(*args, SimpleNamespace(request="none", execution=""), {})
    assert not episode_flow.empty_lookup(*args, SimpleNamespace(request="recommend", execution=""), {})
