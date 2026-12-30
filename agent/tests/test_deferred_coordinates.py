"""Consent, clause coordinates and same-turn extension over a process restart."""
import asyncio
from datetime import timedelta
import json
from types import SimpleNamespace

import pytest

from test_deferred_review import fake, setup
from test_input_journal import NOW, request
from test_journal_resume import reopen
from yining_agent import deferred
from yining_agent.adjudication import InputAudit
from yining_agent.memory import journal, ledger
from yining_agent.memory.facts import Claim


LEAD = "我上月参加了植物拓印体验"
TEXT = LEAD + "，印了四张蓝色棉布。"
PART = dict(subject="我", attribute="体验", domain="experience", value="植物拓印", units=["u0"])
WHOLE = dict(PART, units=["u0", "u1"], value="蓝色棉布")


def advance(core, clock):
    core = reopen(core, clock)
    clock[0] += timedelta(seconds=3)
    return core


@pytest.mark.parametrize("owner", ["我", "我哥哥"])
@pytest.mark.parametrize("vote,accepted", [
    (dict(lead="u0"), True), (dict(lead="u1"), False),
    (dict(lead="u0", subject="同事"), False), (dict(lead="u0", supported=False), False),
    ({}, False),
])
def test_missing_property_survives_restart_only_with_two_matching_citations(tmp_path, owner, vote, accepted):
    lead = owner + "在学吹笛子"
    text = lead + "，最爱吹民谣。"
    core, clock = setup(tmp_path, text)
    req = request()
    req.input.text = text
    with core.store.transaction() as db:
        first = ledger.Assertion(owner, "乐器", "笛子", "add")
        assert ledger.apply(core.store, db, req, first, True) == "ADD"
        db.execute("UPDATE turns SET trace=?", (json.dumps(dict(claims=["confirmed", "unbound"])),))
        db.execute("UPDATE mem_input_journal SET remaining=?", (json.dumps(["u1"]),))
    core = advance(core, clock)

    async def reply(job):
        packet = json.loads(job["messages"][-1]["content"])
        assert packet["source_units"] == {"u1": "最爱吹民谣"}
        assert packet["property_leads"] == {"u0": lead}
        if "items" not in packet:
            return json.dumps(dict(items=[dict(subject=owner, attribute="曲风", domain="attribute",
                                               value="民谣", units=["u1"])]))
        assert "subject" not in packet["items"]["f0"]
        verdict = dict(kind="attribute", supported=True, subject=owner) | vote
        return json.dumps(dict(votes={"f0": verdict}))

    core.provider._complete = reply
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        rows = core.store.list(db, "player", history=True)
        assert {r.binding.literal for r in rows} == ({"笛子", "民谣"} if accepted else {"笛子"})
        assert all(r.binding.subject == owner for r in rows)


@pytest.mark.parametrize("verdict,expected", [
    (dict(lead="u0", subject="我"), "extended"),
    (dict(lead="u1", subject="我"), "rejected"),
    (dict(lead="u0", subject="表妹"), "rejected"),
    (dict(subject="我"), "incomplete"),
])
def test_only_same_owner_continuation_extends_committed_lead_after_restart(tmp_path, verdict, expected):
    core, clock = setup(tmp_path, TEXT)
    fake(core.provider, [PART], [True])
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        original, = core.store.list(db, "player")
        assert original.content == LEAD
        assert json.loads(db.execute("SELECT remaining FROM mem_input_journal").fetchone()[0]) == ["u1"]
    core = advance(core, clock)

    async def reply(job):
        packet = json.loads(job["messages"][-1]["content"])
        assert packet["source_units"] == {"u1": "印了四张蓝色棉布"}
        assert packet["event_leads"] == {"u1": "u0"}
        if "items" not in packet:
            return json.dumps(dict(items=[PART, WHOLE]))
        assert list(packet["items"]) == ["f0"]
        return json.dumps(dict(votes={"f0": dict(kind="experience", supported=True, **verdict)}))

    core.provider._complete = reply
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        record, = core.store.list(db, "player", history=True)
        assert record.id == original.id and record.created_at == NOW and record.binding == original.binding
        assert record.content == (TEXT[:-1] if expected == "extended" else LEAD)
        assert journal.pending(db, "player", "one") is (expected == "incomplete")
        assert "蓝色" not in db.execute("SELECT trace FROM turns").fetchone()[0]


def test_completed_property_does_not_steal_second_owners_matching_value(tmp_path):
    text = "我修的课程是摄影，我同学选的课也是摄影。"
    core, _ = setup(tmp_path, text)
    req = request()
    req.input.text = text
    with core.store.transaction() as db:
        assert ledger.apply(core.store, db, req, ledger.Assertion("我", "课程", "摄影", "add"), True) == "ADD"
    one = dict(subject="我", attribute="选修课", domain="attribute", value="摄影", units=["u0"])
    other = dict(one, subject="我同学", units=["u1"])

    async def reply(job):
        packet = json.loads(job["messages"][-1]["content"])
        assert list(packet["source_units"]) == ["u1"]
        if "items" not in packet:
            return json.dumps(dict(items=[one, other]))
        assert [item["subject"] for item in packet["items"].values()] == ["我同学"]
        return json.dumps(dict(votes={"f0": dict(kind="attribute", supported=True, subject="我同学")}))

    core.provider._complete = reply
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        rows = core.store.list(db, "player", history=True)
        assert {m.binding.subject for m in rows} == {"我", "我同学"}
        assert not journal.pending(db, "player", "one")


def test_conflicting_open_property_kept_separately_without_reviving_denied_sibling(tmp_path):
    text = "我常去的地方是松林。我同事的专业是历史。"
    core, _ = setup(tmp_path, text)
    prior = request()
    prior.turn_id = "prior"
    prior.input.text = "我常去的地方是湖边。"
    with core.store.transaction() as db:
        assert ledger.apply(core.store, db, prior, ledger.Assertion("我", "常去地点", "湖边", "add"), True) == "ADD"
    one = dict(subject="我", attribute="常去地点", domain="attribute", value="松林", units=["u0"])
    other = dict(one, subject="我同事", attribute="专业", value="历史", units=["u1"])
    fake(core.provider, [one, other], [True, False])
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        current, = core.store.list(db, "player", history=True)
        assert current.value == "湖边"
        assert json.loads(db.execute("SELECT remaining FROM mem_input_journal").fetchone()[0]) == ["u0"]
        trace = json.loads(db.execute("SELECT trace FROM turns").fetchone()[0])
        assert trace["input_pending"] and trace["background_review"]["writes"] == ["CLARIFY"]
        assert trace["background_review"]["status"] == "partial"


@pytest.mark.parametrize("lost_proof", [True, False])
def test_missing_citation_or_unbound_owner_is_not_a_veto_but_still_needs_fresh_evidence(tmp_path, lost_proof):
    text = "我同桌学的是地理。我队友学的是天文。"
    core, clock = setup(tmp_path, text)
    req = request()
    req.input.text = text
    claims = [Claim("我同桌", "专业", "地理", "add", ""), Claim("我队友", "专业", "天文", "add", "")]
    vote = InputAudit(approved=[0], event="none", action=False, mind=False, coverage=True,
                      citations={"1": "u1"} if lost_proof else {"0": "u0", "1": "u1"})
    trace = dict(claims=["unconfirmed" if lost_proof else "unbound", "unconfirmed"])
    deferred.remember_veto(trace, text, SimpleNamespace(facts=claims), vote)
    assert trace["rejected_units"] == ["u1"]
    with core.store.transaction() as db:
        assert journal.restrict_pending(db, req, trace)
        db.execute("UPDATE turns SET trace=?", (json.dumps(trace),))
    one = dict(subject="我同桌", domain="attribute", value="地理", attribute="专业", units=["u0"])
    other = dict(one, subject="我队友", value="天文", units=["u1"])
    # No fact after an empty extraction or a grant without a fresh owner.
    for i, items in enumerate(([], [one, other])):
        fake(core.provider, items, [True])
        assert asyncio.run(deferred.recover_one(core))
        with core.store.transaction() as db:
            assert not core.store.list(db, "player")
            assert json.loads(db.execute("SELECT remaining FROM mem_input_journal").fetchone()[0]) == ["u0"]
        core = advance(core, clock)
        clock[0] += timedelta(seconds=i)

    async def reply(job):
        packet = json.loads(job["messages"][-1]["content"])
        assert list(packet["source_units"]) == ["u0"]
        if "items" not in packet:
            return json.dumps(dict(items=[one, other]))
        assert list(packet["items"]) == ["f0"]
        return json.dumps(dict(votes={"f0": dict(kind="attribute", supported=True, subject="我同桌")}))

    core.provider._complete = reply
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        current, = core.store.list(db, "player")
        assert current.value == "地理" and current.binding.subject == "我同桌"
        assert not journal.pending(db, "player", "one")


@pytest.mark.parametrize("statuses", [["unbound"], ["unbound", "unbound"], ["unconfirmed"]])
def test_unresolved_input_without_an_explicit_veto_survives_empty_extraction(tmp_path, statuses):
    core, _ = setup(tmp_path, TEXT)
    req = request()
    req.input.text = TEXT
    trace = dict(claims=statuses)
    if statuses == ["unconfirmed"]:
        vote = InputAudit(approved=[0], event="none", coverage=True, mind=False, action=False,
                          antecedents={"0": "u0"})
        claims = [Claim("我", "体验", "植物拓印", "add", "", "experience")]
        deferred.remember_veto(trace, TEXT, SimpleNamespace(facts=claims), vote)
        assert trace["incomplete_bindings"] == ["u0"] and "rejected_units" not in trace
    with core.store.transaction() as db:
        assert journal.restrict_pending(db, req, trace)
        db.execute("UPDATE turns SET trace=?", (json.dumps(trace),))
    fake(core.provider, [], [])
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")
        assert json.loads(db.execute("SELECT remaining FROM mem_input_journal").fetchone()[0]) == ["u0", "u1"]


def test_later_binding_gap_never_revives_an_explicit_refusal(tmp_path):
    core, _ = setup(tmp_path, TEXT)
    req = request()
    req.input.text = TEXT
    trace = dict(claims=["unconfirmed"])
    read = SimpleNamespace(facts=[Claim("我", "体验", "植物拓印", "add", "", "experience")])
    for approved in ([], [0]):
        vote = InputAudit(approved=approved, event="none", coverage=True, mind=False, action=False,
                          antecedents={"0": "u0"})
        deferred.remember_veto(trace, TEXT, read, vote)
    assert trace["rejected_units"] == ["u0"] and not trace.get("incomplete_bindings")
    with core.store.transaction() as db:
        assert journal.restrict_pending(db, req, trace)
        db.execute("UPDATE turns SET trace=?", (json.dumps(trace),))
    calls = fake(core.provider, [WHOLE], [True])
    assert asyncio.run(deferred.recover_one(core)) and len(calls) == 1
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")
