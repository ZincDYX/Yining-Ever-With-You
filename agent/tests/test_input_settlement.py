"""A dialogue exit may stop the performance, never widen input permissions."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from test_episodes import Stage
from test_live import body
from yining_agent import deferred, episode_flow, episodes, semantic
from yining_agent.contracts import TurnRequest
from yining_agent.coordinator import Coordinator
from yining_agent.memory import MemoryStore, journal
from yining_agent.memory.ledger import Assertion
from yining_agent.planning import say
from yining_agent.source_scope import SourceScope


@pytest.fixture
def core(tmp_path):
    store = MemoryStore(tmp_path / "events.sqlite")
    try:
        yield Coordinator(store, Stage(), "FullSystem", "unity")
    finally:
        store.close()


def admission(text):
    req = TurnRequest.model_validate(body())
    req.input.text = text
    return req


def exercise(core, req, monkeypatch, route, record):
    async def perform(dialogue, request, trace, confirmed):
        record(trace, confirmed)
        if route == "cancel":
            assert core.cancel("case", "session", req.turn_id)["cancelled"]
            await asyncio.sleep(0)
            pytest.fail("cancelled task continued")
        if route == "timeout":
            raise asyncio.TimeoutError
        if route == "denied":
            raise ValueError("review_unsupported")
        return say("我知道啦。"), confirmed.decision, []

    monkeypatch.setattr(episode_flow, "run", perform)
    if route == "cancel":
        with pytest.raises(HTTPException) as error:
            asyncio.run(core.turn(req))
        assert error.value.status_code == 409
        assert not core.cancel("case", "session", req.turn_id)["cancelled"]
    else:
        plan = asyncio.run(core.turn(req))
        assert not plan.actions
        assert asyncio.run(core.turn(req)) == plan
    assert not core.dialogue._inputs and not core.pending


@pytest.mark.parametrize("route", ["cancel", "timeout", "denied", "done"])
@pytest.mark.parametrize("partial", [False, True])
def test_verified_input_and_veto_have_one_exit_policy(core, monkeypatch, route, partial):
    req = admission("我的相册是紫色的。" + ("家里的挂钟是方的。我姐的围巾是橙色。" if partial else ""))

    def record(trace, confirmed):
        trace["claims"] = ["confirmed"]
        if partial:
            trace.update(rejected_units=["u1"], incomplete_bindings=["u2"])
            trace["claims"].extend(["unconfirmed", "unbound"])
        decision = semantic.Decision(episode=True, accepted=(Assertion("我", "相册颜色", "紫色", "add"),))
        confirmed.retain(SimpleNamespace(handles={}), decision)

    exercise(core, req, monkeypatch, route, record)
    with core.store.transaction() as db:
        assert [row.value for row in core.store.list(db, "case")] == ["紫色"]
        trace = json.loads(db.execute("SELECT trace FROM turns").fetchone()[0])
        assert trace["confirmed_input"] and trace["fact_results"] == ["ADD"]
        job = journal.claim(db, core.store.now())
        if partial:
            assert job.rejected == ("u1",) and job.remaining == ("u0", "u2") and job.require_owner
        else:
            assert not job and not journal.pending(db, "case", req.turn_id)


@pytest.mark.parametrize("route", ["cancel", "timeout", "denied"])
@pytest.mark.parametrize("kind", ["questions", "unseen_clause", "mixed", "damaged", "unavailable", "low_confidence"])
def test_only_independently_verified_pure_questions_skip_recovery(core, monkeypatch, route, kind):
    question = "你想听哪首歌"
    text = question if kind not in ("unseen_clause", "mixed") else "我会弹钢琴。" + question
    req = admission(text)

    def record(trace, confirmed):
        read = episodes.Reading(who="question", confidence=.4 if kind == "low_confidence" else .99,
                                event="none", facts=[], recall=False, appraisal=None, feeling=None, reliability=None)
        source = SourceScope(owner="character", presentation="voice", questions=[("other", question)],
                             disclosures=["u0"] if kind == "mixed" else [])
        confirmed.observe(read, source)
        if kind == "damaged":
            trace["invalid_claims"] = [0]
        if kind == "unavailable":
            trace["source_unavailable"] = True

    exercise(core, req, monkeypatch, route, record)
    with core.store.transaction() as db:
        assert journal.pending(db, "case", req.turn_id) is (kind != "questions")
        assert not core.store.list(db, "case")
    if kind == "questions":
        assert not asyncio.run(deferred.recover_one(core))


def test_process_exit_does_not_forget_a_rejection_or_expand_previous_scope(core):
    req = admission("我想起个事。你不在的时候我有点累。我朋友在练声。")
    with core.store.transaction() as db:
        core.prepare(db, req)
        assert journal.stage(db, req, core.store.now(), enabled=True)
    journal.checkpoint(core.store, req, {"rejected_units": ["u0"], "note": req.input.text})
    journal.checkpoint(core.store, req, {"rejected_units": ["u1"]})
    with core.store.transaction() as db:
        assert req.input.text not in db.execute("SELECT trace FROM turns").fetchone()[0]
        db.execute("UPDATE turns SET status='timed_out'")
        job = journal.claim(db, core.store.now())
        assert job.remaining == ("u2",)
