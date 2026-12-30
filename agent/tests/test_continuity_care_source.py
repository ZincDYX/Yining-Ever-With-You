"""A verified utterance can outlive the reading without granting relationship credit."""
import asyncio

import pytest

from test_continuity_statements import snapshot
from test_grounded_affect import coordinator, reading, turn
from yining_agent import grounded, grounded_records


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")


def observe(monkeypatch, req, confidence=.72, quote="player", **vote):
    async def review(model, instruction, view, *args, **kwargs):
        assert set(view) == {"player", "statements"}
        assert view["player"] == req.input.text
        defaults = dict(statement="s0", directly_from_player=True, for_partner=True, basis="already_done")
        return grounded_records.CareEvidence(**(defaults | vote)).model_dump_json()

    monkeypatch.setattr(grounded_records, "request", review)
    affect = reading(req, "care", confidence=confidence, quote=quote, reliability=9).model_dump()
    for key, schema in (("appraisal", grounded.AppraisalFields), ("feeling", grounded.FeelingFields)):
        affect[key] = dict(zip(schema.model_fields, affect[key], strict=True))
    report = grounded.resolve_quotes(dict(affect=affect), req.input.text)["affect"]
    trace = {}
    checked = asyncio.run(grounded_records.corroborate(None, req.input.text, report, trace))
    return dict(facts=[], affect=checked, corroborated_event="care" if checked else None), trace


@pytest.mark.parametrize("statement,question,quote,basis", [
    ("我按我们商量好的时间，替你和我订好了双人陶艺课。", "", "player", "already_done"),
    ("我核對過日期，給妳和我都留了位置。", "妳想坐前面嗎？", "u1", "already_done"),
    ("昨天散场时，我收好了你交给我的伞。", "", "u1", "already_done"),
    ("我看了天气，我又帮你带了件外套。", "", "player", "already_done"),
    ("我给你准备好了午餐。", "", "player", "already_done"),
    ("我知道你最近很忙，我挺挂念你的。", "", "player", "expressed_now"),
])
def test_repeated_pronouns_keep_one_complete_utterance(monkeypatch, tmp_path, statement, question, quote, basis):
    db_path = tmp_path / "care.db"
    core = coordinator(db_path)
    req = turn(statement + question)
    raw, trace = observe(monkeypatch, req, quote=quote, basis=basis)
    with core.store.transaction() as db:
        before = core.psy.state(db, req.profile_id)
        decision = grounded.settle(raw, req, snapshot(core, db, req), True, trace)
        assert decision.testimony == statement and not decision.event and decision.mind is None, trace
        core.evidence(db, req, decision=decision)
        assert decision.testimony_recorded and not decision.reflection_recorded
    core = coordinator(db_path)
    with core.store.transaction() as db:
        later = turn("上次走之前我说了什么？", "next", 2)
        item, = snapshot(core, db, later).evidence.values()
        assert item["event"] == "statement" and item["source"] == statement
        assert core.psy.state(db, req.profile_id).relationship == before.relationship


@pytest.mark.parametrize("text", [
    "我同事按之前的约定，替你和我订好了车票。",
    "我看过时刻表，他替你和我订好了车票。",
    "我想了想，我姐姐帮你订好了车票。",
    "我下班后，朋友替你和我订好了车票。",
    "我下班后，朋友替你订好了车票。",
    "我请他帮你订好了车票。",
    "按你和我的计划，替你和我订好了车票。",
    "我看了时间，没替你和我订车票。",
    "我看了时间，准备替你和我订车票。",
    "我看了时间，明天会替你和我订车票。",
    "我会给你订车票。",
    "我不会给你订车票。",
    "假如我有空，替你和我订好车票。",
    "我听说，他已经替你和我订好了车票。",
    "我看了时间，替你和我订好了车票吗？",
])
@pytest.mark.parametrize("confidence", [.72, .99])
def test_positive_review_cannot_override_local_veto(monkeypatch, tmp_path, text, confidence):
    core = coordinator(tmp_path / "care.db")
    req = turn(text)
    raw, trace = observe(monkeypatch, req, confidence)
    with core.store.transaction() as db:
        decision = grounded.settle(raw, req, snapshot(core, db, req), True, trace)
        assert trace.get("affect_status") != "invalid"
        assert not decision.testimony and not decision.event and not decision.mind


@pytest.mark.parametrize("vote,consent", [
    (dict(directly_from_player=False), True),
    (dict(for_partner=False), True),
    (dict(basis="unverified"), True),
    (dict(statement="s1"), True),
    ({}, False),
])
def test_no_cross_sentence_grant_or_consent_bypass(monkeypatch, tmp_path, vote, consent):
    core = coordinator(tmp_path / "care.db")
    req = turn("我核对过日期，给你和我留了位置。我也买了点心。")
    raw, trace = observe(monkeypatch, req, quote="u1", **vote)
    with core.store.transaction() as db:
        decision = grounded.settle(raw, req, snapshot(core, db, req), consent, trace)
        assert not decision.testimony and not decision.event and not decision.mind
