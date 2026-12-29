"""Independent recovery under partial responses, restarts and transaction failures."""
import asyncio
from datetime import timedelta
import json

import pytest

from test_deferred_review import ITEM, LINE, fake, setup
from test_episodes import Stage, app, ask
from test_input_journal import NOW, request, stage
from yining_agent import deferred
from yining_agent.coordinator import Coordinator, migrate
from yining_agent.memory import MemoryStore, db as schema, journal, ledger
from yining_agent.model_request import RateLimited


SECOND = dict(units=["u2"], subject="我同学", domain="attribute", attribute="专业", value="建筑学")
THIRD = dict(units=["u3"], subject="我老师", domain="attribute", attribute="乐器", value="手风琴")
TEXT = LINE + "我同学学的是建筑学。我老师演奏手风琴。"


def reopen(core, clock):
    core.store.close()
    store = MemoryStore(core.store.path, clock=lambda: clock[0])
    return Coordinator(store, Stage(), "FullSystem", "unity")


@pytest.mark.parametrize("extra", [False, True])
def test_foreground_veto_survives_turn_close_and_next_idle_review(extra):
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        core = client.app.state.core
        text = "我同学学的是建筑学。" + ("我老师演奏手风琴。" if extra else "")
        trace, _, body = ask(client, model, text, who="other", approved=False,
                             facts=[("我同学", "专业", "建筑学", "add", "")])
        assert trace["rejected_units"] == ["u0"]
        with core.store.transaction() as db:
            assert journal.pending(db, "case", body["turn_id"]) is extra
            if extra:
                assert json.loads(db.execute("SELECT remaining FROM mem_input_journal").fetchone()[0]) == ["u1"]
        calls = fake(model, [dict(SECOND, units=["u0"]), dict(THIRD, units=["u1"])],
                     [True], kind="attribute")
        assert asyncio.run(deferred.recover_one(core)) is extra
        assert len(calls) == (2 if extra else 0)
        with core.store.transaction() as db:
            rows = core.store.list(db, "case")
            assert [m.value for m in rows if m.kind == "note"] == (["手风琴"] if extra else [])


@pytest.mark.parametrize("field", ["claims", "initial_claims", "supplement_status"])
def test_legacy_veto_without_coordinates_does_not_reopen_after_upgrade(tmp_path, field):
    core, _ = setup(tmp_path, TEXT)
    with core.store.transaction() as db:
        db.execute("UPDATE turns SET trace=?", (json.dumps({field: ["confirmed", "unconfirmed"]}),))
    calls = fake(core.provider, [ITEM, SECOND], [True, True], kind="attribute")
    assert asyncio.run(deferred.recover_one(core))
    assert not calls
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")
        assert journal.pending(db, "player", "one")
        assert json.loads(db.execute("SELECT trace FROM turns").fetchone()[0])["background_review"]["status"] == "suspended"


def test_upgrade_v4_preserves_leases_and_never_widens_partial_checkpoint(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    with monkeypatch.context() as patch:
        patch.setattr(schema, "_MIGRATIONS", schema._MIGRATIONS[:4])
        old = MemoryStore(path)
        migrate(old)
        with old.transaction() as db:
            req = request()
            req.input.text = TEXT
            stage(db, req)
            db.execute("UPDATE mem_input_journal SET token='active', available=?, attempts=1",
                       ((NOW + timedelta(seconds=7)).timestamp(),))
        old.close()
    store = MemoryStore(path)
    with store.transaction() as db:
        assert db.execute("SELECT max(version) FROM mem_schema").fetchone()[0] >= 5
        assert journal.claim(db, NOW) is None
        now = NOW + timedelta(seconds=7)
        job = journal.claim(db, now)
        assert job.text == TEXT and job.remaining is None and job.attempts == 2
        assert journal.retry(db, job, now, remaining=("u2",))
        later = now + timedelta(seconds=4)
        job = journal.claim(db, later)
        assert job.remaining == ("u2",)
        with pytest.raises(ValueError, match="invalid_review_scope"):
            journal.retry(db, job, later, remaining=("u0", "u2"))
        assert journal.current(db, job, later)
        journal.purge(db, "player")
        assert not journal.consume(db, job, later)


@pytest.mark.parametrize("failure", ["extraction", "missing", "malformed"])
def test_retry_only_unanswered_unit_after_restart_and_capacity_pause(tmp_path, failure):
    core, clock = setup(tmp_path, TEXT)
    seen = []

    async def first(job):
        body = json.loads(job["messages"][-1]["content"])
        if "items" not in body:
            last = dict(THIRD, units=[]) if failure == "extraction" else THIRD
            return json.dumps(dict(items=[ITEM, SECOND, last]))
        votes = dict(f0=dict(kind="experience", supported=True), f1=dict(kind="attribute", supported=False))
        if failure == "malformed":
            votes["f2"] = dict(kind="attribute", supported="yes")
        return json.dumps(dict(votes=votes))

    core.provider._complete = first
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        record, = core.store.list(db, "player")
        assert record.content == LINE[:-1]
        assert json.loads(db.execute("SELECT remaining FROM mem_input_journal").fetchone()[0]) == ["u3"]

    async def resume(job):
        body = json.loads(job["messages"][-1]["content"])
        assert body["player"] == TEXT
        assert body["source_units"] == {"u3": "我老师演奏手风琴"}
        seen.append(body)
        if "items" not in body:
            # A model may echo already settled candidates from the context.
            return json.dumps(dict(items=[ITEM, SECOND, THIRD]))
        assert list(body["items"]) == ["f0"] and body["items"]["f0"]["units"] == ["u3"]
        if len(seen) == 2:
            raise RateLimited("model_rate_limited")
        return json.dumps(dict(votes={"f0": dict(kind="attribute", supported=True)}))

    for delay in (2, 5):
        core = reopen(core, clock)
        core.provider._complete = resume
        assert not asyncio.run(deferred.recover_one(core))
        clock[0] += timedelta(seconds=delay)
        assert asyncio.run(deferred.recover_one(core))
    assert len(seen) == 4
    with core.store.transaction() as db:
        rows = core.store.list(db, "player")
        assert len(rows) == 2
        assert {m.binding.subject: m.value for m in rows} == {"我": "木工课", "我老师": "手风琴"}
        assert all(m.created_at == NOW for m in rows)
        assert not journal.pending(db, "player", "one")
        trace = db.execute("SELECT trace FROM turns").fetchone()[0]
        assert "手风琴" not in trace and "建筑学" not in trace


def test_unknown_vote_must_not_break_a_same_owner_slot_tie(tmp_path):
    core, _ = setup(tmp_path, "我学的语言是法语，我学的语言是德语。")
    items = [dict(subject="我", attribute="语言", domain="attribute", value=v, units=[f"u{i}"])
             for i, v in enumerate(["法语", "德语"])]
    fake(core.provider, items, [True])
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")
        assert not journal.pending(db, "player", "one")


@pytest.mark.parametrize("veto", [
    dict(kind="attribute", supported=False, explanation="rejected"),
    dict(kind="relationship"), dict(kind="revision", supported=1),
])
def test_malformed_approval_never_reopens_a_vetoed_unit(tmp_path, veto):
    core, _ = setup(tmp_path, TEXT)

    async def judge(job):
        if deferred.EXTRACT in job["messages"][0]["content"]:
            return json.dumps(dict(items=[ITEM, SECOND, THIRD]))
        return json.dumps(dict(votes=dict(f0=dict(kind="experience", supported=True),
                                          f1=veto, f2=dict(kind="attribute", supported=1))))

    core.provider._complete = judge
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        event, = core.store.list(db, "player")
        assert event.content == LINE[:-1]
        assert json.loads(db.execute("SELECT remaining FROM mem_input_journal").fetchone()[0]) == ["u3"]


def test_out_of_range_vote_ids_cannot_change_owners_by_position(tmp_path):
    core, _ = setup(tmp_path, TEXT)
    fake(core.provider, [ITEM, SECOND], [True, True, True], kind="attribute")
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")
        assert journal.pending(db, "player", "one")


def test_background_cannot_supersede_a_preference_but_can_add_an_unrelated_owner(tmp_path):
    core, _ = setup(tmp_path, "我最喜欢咖啡。我同学学的是建筑学。")
    with core.store.transaction() as db:
        core.store.learn(db, "player", "prior", "earlier", "我喜歡紅茶")
        previous, = core.store.list(db, "player")
    drink = dict(subject="我", attribute="飲品", value="咖啡", domain="drink", units=["u0"])
    fake(core.provider, [drink, dict(SECOND, units=["u1"])], [True, True], kind="attribute")
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        rows = core.store.list(db, "player")
        assert previous in rows and len(rows) == 2
        assert any(m.value == "建筑学" and m.binding.subject == "我同学" for m in rows)
        assert not journal.pending(db, "player", "one")


def test_rollback_keeps_previous_scope_and_forbids_noncontiguous_citations(tmp_path, monkeypatch):
    core, clock = setup(tmp_path, "我去看展，经过桥洞，画了三幅速写。")
    with core.store.transaction() as db:
        job = journal.claim(db, NOW)
        assert journal.retry(db, job, NOW, remaining=("u0", "u2"))
    clock[0] += timedelta(seconds=2)
    calls = fake(core.provider, [dict(ITEM, units=["u0", "u2"], value="看展")], [True])
    assert asyncio.run(deferred.recover_one(core)) and len(calls) == 1
    clock[0] += timedelta(seconds=4)
    with core.store.transaction() as db:
        job = journal.claim(db, clock[0])
        assert job.remaining == ("u0", "u2")

    def fail(*_):
        raise RuntimeError("test rollback")

    monkeypatch.setattr(ledger, "apply_deferred", fail)
    assertion = ledger.Assertion("我", "展会", "看展", "add", excerpt="我去看展")
    with pytest.raises(RuntimeError, match="test rollback"):
        deferred.apply(core, job, deferred.Findings((assertion,), ("u2",)), {})
    with core.store.transaction() as db:
        assert journal.current(db, job, clock[0])
        assert json.loads(db.execute("SELECT remaining FROM mem_input_journal").fetchone()[0]) == ["u0", "u2"]
        assert not core.store.list(db, "player")
