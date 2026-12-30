"""A reviewed account of a past agreement can warrant quotation without blame."""
import asyncio

import pytest

from test_continuity_statements import remember_turn, snapshot
from test_grounded_affect import coordinator, reading, turn
from yining_agent import grounded, grounded_records
from yining_agent.psychology.service import open_issues


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")


def proposal(req, quote="u1", confidence=.90):
    affect = reading(req, "breach", quote=quote, confidence=confidence, reliability=-9).model_dump()
    for key, schema in (("appraisal", grounded.AppraisalFields), ("feeling", grounded.FeelingFields)):
        affect[key] = dict(zip(schema.model_fields, affect[key], strict=True))
    return grounded.resolve_quotes(dict(facts=[], affect=affect), req.input.text)


def reviewed(monkeypatch, req, quote="u1", confidence=.90, **vote):
    async def review(model, instruction, view, *args, **kwargs):
        assert kwargs["schema"] is grounded_records.CommitmentEvidence
        assert view["player"] == req.input.text and "memory" not in view
        evidence = dict(player_is_actor=True, explicit_agreement=True, claim_supported=True)
        return grounded_records.CommitmentEvidence(**(evidence | vote)).model_dump_json()

    monkeypatch.setattr(grounded_records, "request", review)
    raw, trace = proposal(req, quote, confidence), {}
    raw["affect"] = asyncio.run(grounded_records.corroborate(None, req.input.text, raw["affect"], trace))
    return raw, trace


@pytest.mark.parametrize("statement,question,quote,confidence", [
    ("咱们约好周末才开的包裹，我提前撕开了。", "", "u1", .90),
    ("我们约好等你回来再看，我提前看了结果。", "你现在想知道吗？", "u1", .93),
    ("我們說好下週才公布，我昨天就發布了消息。", "", "player", .51),
    ("说好一起拆的信，我自己先拆了。", "你生气了吗？", "u1", .72),
])
def test_restart_retains_the_complete_utterance_but_no_blame(
        monkeypatch, tmp_path, statement, question, quote, confidence):
    path = tmp_path / "statement.db"
    core = coordinator(path)
    req = turn(statement + question)
    raw, trace = reviewed(monkeypatch, req, quote, confidence)
    assert trace["agreement_review"] is True and raw["affect"]["quote"] == statement
    with core.store.transaction() as db:
        remember_turn(db, req)
        before = core.psy.state(db, req.profile_id)
        decision = grounded.settle(raw, req, snapshot(core, db, req), True, trace)
        assert decision.testimony == statement, trace
        assert not decision.event and not decision.event_quote and not decision.mind
        core.evidence(db, req, decision=decision)
        assert decision.testimony_recorded and not decision.event_recorded and not decision.reflection_recorded

    core = coordinator(path)
    with core.store.transaction() as db:
        later = turn("上次我最后跟你说了什么？", "later", 2)
        book = snapshot(core, db, later)
        ref, = book.event_history.previous_last.handles
        assert list(book.evidence) == [ref]
        assert book.evidence[ref]["event"] == "statement" and book.evidence[ref]["source"] == statement
        row, = core.store.list(db, req.profile_id)
        assert row.is_statement and not open_issues([row]) and not core.psy.events(db, req.profile_id)
        after = core.psy.state(db, req.profile_id)
        assert after.relationship == before.relationship and after.affect == before.affect


def test_verified_statement_subsumes_only_the_overlapping_personal_note(monkeypatch, tmp_path):
    core = coordinator(tmp_path / "notes.db")
    req = turn("咱们约好周末才开的包裹，我提前撕开了。我昨天去了市集。")
    raw, trace = reviewed(monkeypatch, req)
    raw["facts"] = [
        dict(domain="experience", subject="我", quote="我提前撕开了", attribute="拆包裹", value="提前撕开了"),
        dict(domain="experience", subject="我", quote="我昨天去了市集", attribute="外出", value="市集"),
    ]
    with core.store.transaction() as db:
        decision = grounded.settle(raw, req, snapshot(core, db, req), True, trace)
        assert decision.testimony == "咱们约好周末才开的包裹，我提前撕开了。"
        assert trace["claims"] == ["relationship", "confirmed"]
        other, = decision.accepted
        assert other.excerpt == "我昨天去了市集"


@pytest.mark.parametrize("supported", [True, False])
def test_secondary_extraction_cannot_reintroduce_an_action(monkeypatch, supported):
    req = turn("我们约好一起选座，我昨天先选了。我昨天去了市集。")
    report = proposal(req)["affect"]
    raw, trace = reviewed(monkeypatch, req, claim_supported=supported)
    duplicate = dict(operation="add", quote="我昨天先选了", antecedent="")
    unrelated = dict(operation="add", quote="我昨天去了市集", antecedent="")
    kept = grounded_records.reserve_incident(
        req.input.text, report, raw["affect"], [duplicate, unrelated], trace)
    assert kept == [unrelated]
    assert "u1" in trace["rejected_units"] and "u2" not in trace["rejected_units"]


@pytest.mark.parametrize("vote", [
    dict(player_is_actor=False), dict(explicit_agreement=False), dict(claim_supported=False),
])
def test_a_negative_vote_never_grants_testimony(monkeypatch, tmp_path, vote):
    req = turn("我们约好一起选座，我昨天先选了。")
    core = coordinator(tmp_path / "rejected.db")
    raw, trace = reviewed(monkeypatch, req, **vote)
    assert raw["affect"] is None and trace["agreement_review"] is False
    with core.store.transaction() as db:
        decision = grounded.settle(raw, req, snapshot(core, db, req), True, trace)
        assert not decision.testimony and not decision.event and not decision.mind


@pytest.mark.parametrize("confidence,consent,vote", [
    (.50, True, True), (.93, False, True), (.93, True, None), (.93, True, False),
])
def test_no_grant_from_an_unreviewed_or_unauthorized_reading(monkeypatch, tmp_path, confidence, consent, vote):
    req = turn("我们约好一起选座，我昨天先选了。")
    core = coordinator(tmp_path / "unsupported.db")
    if vote:
        raw, trace = reviewed(monkeypatch, req, confidence=confidence)
    else:
        raw = proposal(req, quote="player", confidence=confidence)
        trace = {} if vote is None else {"agreement_review": vote}
    with core.store.transaction() as db:
        decision = grounded.settle(raw, req, snapshot(core, db, req), consent, trace)
        assert not decision.testimony and not decision.event and not decision.mind
        core.evidence(db, req, decision=decision)
        assert not core.store.list(db, req.profile_id)


@pytest.mark.parametrize("text", [
    "我们约好周末才看结果，她提前看了。",
    "咱们约好周末才看结果，我同事提前看了。",
    "我们约好周末才看结果，我没有提前看。",
    "我们约好周末才看结果，假如我提前看了。",
    "我们约好周末才看结果，我提前看了吗？",
    "我们约好周末才看结果，我提前看了。这句话是假的。",
])
@pytest.mark.parametrize("confidence", [.90, .95])
def test_positive_vote_cannot_rescue_a_disputed_action(monkeypatch, tmp_path, text, confidence):
    req = turn(text)
    core = coordinator(tmp_path / "disputed.db")
    raw, trace = reviewed(monkeypatch, req, confidence=confidence)
    with core.store.transaction() as db:
        decision = grounded.settle(raw, req, snapshot(core, db, req), True, trace)
        assert not decision.testimony and not decision.event and not decision.mind


def test_review_does_not_lower_the_breach_threshold(monkeypatch, tmp_path):
    req = turn("我们约好等你回来再看，我提前看了结果。")
    core = coordinator(tmp_path / "threshold.db")
    with core.store.transaction() as db:
        book = snapshot(core, db, req)
        for score in (.939, .94):
            raw, trace = reviewed(monkeypatch, req, confidence=score)
            decision = grounded.settle(raw, req, book, True, trace)
            if score < .94:
                assert decision.testimony == req.input.text and not decision.event and not decision.mind
            else:
                assert decision.event == "breach" and decision.event_quote == req.input.text
                assert not decision.testimony and decision.mind
