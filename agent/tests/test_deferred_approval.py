"""Independent grants, script-equivalent spans and durable counters."""
import asyncio
from datetime import timedelta
import json
from types import SimpleNamespace

import pytest

from test_deferred_review import setup, fake
from yining_agent import deferred, episode_flow
from yining_agent.memory import journal
from yining_agent.memory.facts import Claim
from yining_agent.source_scope import SourceScope


TEXT = "我去上了编织课，织了两条围巾。"
ITEM = dict(units=["u0", "u1"], subject="我", value="编织课", domain="experience", attribute="手工")


def test_missing_source_vote_does_not_override_conflicting_or_denied_review():
    one = Claim("我", "手工", "编织课", "add", "", "experience")
    two = Claim("我", "作品", "围巾", "add", "", "experience")
    read = SimpleNamespace(event="none", facts=[one, two], who="self", recall=False, action="none")
    source = SourceScope(owner="unclear", presentation="unspecified", question="other")
    vote = SimpleNamespace(occurrence="player_report", approved=[0, 1], direct=[0, 1],
                           event="none", lead="u0", detail="u1")
    def missing():
        return episode_flow._missing_occurrence_vote(vote, read, source, deferred.source_units(TEXT))
    assert missing()
    source.owner = "other"
    assert not missing()
    source.owner = "player"
    vote.occurrence = "reject"
    assert not missing()
    vote.occurrence = "player_report"
    read.facts[1] = two._replace(operation="update")
    assert not missing()


@pytest.mark.parametrize("support", [True, False])
def test_pair_requires_new_whole_grant_then_stops(tmp_path, support):
    core, clock = setup(tmp_path, TEXT)
    with core.store.transaction() as db:
        trace = dict(occurrence_gap=True, incomplete_bindings=["u0", "u1"], claims=["unconfirmed"] * 2)
        # Diagnostic data from an older writer cannot poison the retry.
        trace["background_totals"] = {"writes": {"ADD": []}, "reasons": 1} if support else "unknown"
        db.execute("UPDATE turns SET trace=?", (json.dumps(trace),))
        db.execute("UPDATE mem_input_journal SET remaining=?", (json.dumps(["u0", "u1"]),))
    calls = fake(core.provider, [dict(ITEM, units=["u0"])], [True])
    assert asyncio.run(deferred.recover_one(core)) and len(calls) == 1
    clock[0] += timedelta(seconds=3)

    async def reply(job):
        if deferred.EXTRACT in job["messages"][0]["content"]:
            return json.dumps(dict(items=[ITEM]))
        return json.dumps(dict(votes={"f0": dict(supported=support, kind="experience", subject="我")}))

    core.provider._complete = reply
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        assert not journal.pending(db, "player", "one")
        assert [r.content for r in core.store.list(db, "player")] == ([TEXT[:-1]] if support else [])
        trace = json.loads(db.execute("SELECT trace FROM turns").fetchone()[0])
        assert trace["background_totals"]["reasons"]["incomplete_pair"] == 1


@pytest.mark.parametrize("subject,ok", [("我鄰居", True), ("鄰居", False), ("我鄰居家人", False)])
def test_exact_original_owner_and_totals_survive_a_later_refusal(tmp_path, subject, ok):
    text = "我邻居弹风琴。我同学爱好插花。"
    core, clock = setup(tmp_path, text)
    first = dict(units=["u0"], subject="我鄰居", value="风琴", domain="attribute", attribute="乐器")

    async def reply(job):
        if deferred.EXTRACT in job["messages"][0]["content"]:
            return json.dumps(dict(items=[first]))
        return json.dumps(dict(votes={"f0": dict(supported=True, kind="attribute", subject=subject)}))

    core.provider._complete = reply
    assert asyncio.run(deferred.recover_one(core))
    clock[0] += timedelta(seconds=3)
    second = dict(first, units=["u1"], subject="我同学", value="插花", attribute="爱好")
    fake(core.provider, [second], [False])
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        trace = db.execute("SELECT trace FROM turns").fetchone()[0]
        assert all(s not in trace for s in (subject, "我邻居", "风琴", "插花"))
        data = json.loads(trace)
        assert data["background_review"]["writes"] == []
        assert data["background_totals"]["writes"] == ({"ADD": 1} if ok else {})
        assert data["background_totals"]["reasons"]["denied"] == 1
        assert data["background_totals"]["reasons"].get("owner", 0) == int(not ok)
        assert [m.binding.subject for m in core.store.list(db, "player")] == (["我邻居"] if ok else [])
