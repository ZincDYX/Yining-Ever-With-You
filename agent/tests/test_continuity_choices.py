"""Only admitted experiences may shape later choices. Speech has its own clock."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_continuity_runtime import performance
from test_continuity_statements import snapshot
from test_episodes import app, ask, command
from test_grounded_affect import admit, coordinator, reading, turn
from yining_agent import continuity, grounded, grounded_records
from yining_agent.psychology.service import open_issues
from yining_agent.story import DATES


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")


def test_emotion_recovers_by_visits_not_polls_or_runtime_switches(tmp_path, monkeypatch):
    path = tmp_path / "salience.db"
    core = coordinator(path)
    req = turn("我有一次故意把答應你的事擱著不做。")
    p = req.profile_id
    with core.store.transaction() as db:
        _, start = admit(core, db, req, reading(req, "breach"))
        assert start.model_affect and start.persistence > 0
        core.psy.record(db, p, "v2", "night", "", story_event="overnight", topic="calendar_rest")
        rested = core.psy.state(db, p)
        assert rested == core.psy.state(db, p)
        assert rested.relationship == start.relationship
        assert rested.persistence == pytest.approx(start.persistence * (1 - DATES.recovery))
        assert 0 < rested.affect["anger"] < start.affect["anger"]
        assert len(open_issues(core.store.list(db, p))) == 1
        db.execute("DELETE FROM mem_snapshots WHERE profile_id=?", (p,))
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "grounded")
    core = coordinator(path)
    with core.store.transaction() as db:
        assert core.psy.state(db, p) == rested
        core.psy.record(db, p, "v3", "old", "", story_event="overnight", topic="calendar")
        assert core.psy.state(db, p).affect == rested.affect


@pytest.mark.parametrize("received", [True, False])
def test_mention_requires_receipt_and_does_not_resolve_the_matter(tmp_path, received):
    path = tmp_path / "spoken.db"
    text = "我還在猶豫要不要去外地生活。"
    affect = reading(turn(text), "uncertainty", quote="player").model_dump(exclude={"link"})
    for k, schema in (("appraisal", grounded.AppraisalFields), ("feeling", grounded.FeelingFields)):
        affect[k] = dict(zip(schema.model_fields, affect[k], strict=True))
    with app(path) as (client, model):
        with performance(model, "我有點怕。", affect=affect):
            ask(client, model, text, receipt=True)
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        with performance(model, "你說還在猶豫要不要去外地。", refs=["e0"]) as calls:
            trace, _, _ = ask(client, model, "之前跟妳說的是什麼？", day=2, receipt=received)
        assert trace["live_concerns"] == 1
        first, = dict(calls)["ContinuousTurn"]["continuity"]["stance"]["concerns"]
        assert first["then_closeness"] == -4 and "last_said" not in first
        with performance(model, "讓我想一下。") as calls:
            ask(client, model, "那你呢？", day=2)
        current, = dict(calls)["ContinuousTurn"]["continuity"]["stance"]["concerns"]
        assert current == (dict(first, last_said=2) if received else first)


def test_acknowledgement_keeps_both_sources_until_revoked(tmp_path):
    core = coordinator(tmp_path / "issues.db")
    with core.store.transaction() as db:
        req = turn("我違反了答應你的事。")
        admit(core, db, req, reading(req, "breach"))
        later = turn("我為上次的失約道歉。", "later", 2)
        admit(core, db, later, reading(later, "apology", link="e0"))
        book = snapshot(core, db, later)
        old = next(k for k, v in book.evidence.items() if v["event"] == "breach")
        def choice(book):
            return continuity.concerns(book, book.eligible("current", 0), {}, [])

        matters = choice(book)
        assert any(m.get("responds_to") == [old] for m in matters)
        assert all(m["status"] != "unresolved" for m in matters)
        core.provider.notes = False
        assert not choice(snapshot(core, db, later))
        core.provider.notes = True
        core.store.delete(db, req.profile_id, book.handles[old].id)
        assert not any(m.get("responds_to") for m in choice(snapshot(core, db, later)))


@pytest.mark.parametrize("status", ["acknowledged", "closed", "open"])
def test_an_answer_about_a_resolved_event_does_not_reopen_the_thread(status):
    row = SimpleNamespace(status="active", id="source")
    book = SimpleNamespace(day=3, evidence={"e1": dict(status=status, day=1)},
                           eligible=lambda period, day: {"e1": row})
    db = SimpleNamespace(execute=lambda *_: [
        (3, json.dumps(dict(anchor="source", wish="reconnect")), '["source"]'),
        (1, None, '["source","removed"]')])
    threads, mentioned = continuity.delivered_context(db, turn("嗨。"), book, "")
    assert mentioned == {"e1": 3}
    assert threads == ([dict(wish="reconnect", ref="e1", since=3)] if status == "open" else [])


@pytest.mark.parametrize("verdict", ["ok", "wrong_owner"])
def test_aligned_pronouns_cannot_override_review(tmp_path, verdict):
    path = tmp_path / "words.db"
    text = "我還在猶豫要不要陪你去外地生活。"
    reply = "你還在猶豫要不要陪我去外地生活。"
    affect = reading(turn(text), "uncertainty", quote="player").model_dump(exclude={"link"})
    for k, schema in (("appraisal", grounded.AppraisalFields), ("feeling", grounded.FeelingFields)):
        affect[k] = dict(zip(schema.model_fields, affect[k], strict=True))
    with app(path) as (client, model):
        with performance(model, "我想聽你慢慢說。", affect=affect):
            ask(client, model, text, receipt=True)
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        with performance(model, reply, refs=["e0"], votes=[verdict, verdict], replacement=reply) as calls:
            trace, _, _ = ask(client, model, "我之前在猶豫什麼？", day=2)
        votes = [v for name, v in calls if name == "CompactReview"]
        assert votes[0]["matching_wording"] == ["e0"]
        assert votes[0]["evidence"]["e0"]["玩家原話"] == text
        assert votes[0]["speech"] == reply
        assert bool(trace["error"]) == (verdict != "ok")


@pytest.mark.parametrize("words,basis,accepted", [
    ("我幫你收好了遺落的圍巾。", "already_done", True),
    ("我把你託我保管的照片放回原處了。", "already_done", True),
    ("我沒有幫你收好遺落的圍巾。", "already_done", False),
    ("我同事幫你收好了圍巾。", "already_done", False),
    ("我準備幫你收好圍巾。", "already_done", False),
    ("如果天冷我會幫你拿外套。", "already_done", False),
    ("我幫你收好了圍巾。", "unverified", False),
    ("你今天辛苦了。", "expressed_now", True),
])
def test_care_needs_independent_support(monkeypatch, tmp_path, words, basis, accepted):
    async def review(model, instruction, view, *args, **kwargs):
        assert "memory" not in view and view["statements"] == {"s0": words}
        return grounded_records.CareEvidence(statement="s0", directly_from_player=True,
                                              for_partner=True, basis=basis).model_dump_json()

    monkeypatch.setattr(grounded_records, "request", review)
    req = turn(words)
    trace = {}
    candidate = reading(req, "care").model_dump()
    checked = asyncio.run(grounded_records.corroborate(None, words, candidate, trace))
    core = coordinator(tmp_path / "care.db")
    with core.store.transaction() as db:
        book = snapshot(core, db, req)
        decision = grounded.settle(dict(facts=[], affect=checked), req, book, True, trace)
        assert (decision.event == "care") is accepted
        assert decision.event_quote == (words if accepted else "")


@pytest.mark.parametrize("words,basis,consent,save", [
    ("我替你寄出了那份申请。", "already_done", True, True),
    ("我很在意你自己的感受。", "expressed_now", True, True),
    ("我替你寄出了那份申请。", "already_done", False, False),
    ("我替你寄出了那份申请。", None, True, False),
    ("我没有替你寄出申请。", "already_done", True, False),
    ("我姐姐替你寄出了申请。", "already_done", True, False),
    ("假如我替你寄出了申请。", "already_done", True, False),
])
def test_checked_care_can_preserve_speech_without_credit(tmp_path, words, basis, consent, save):
    core = coordinator(tmp_path / "account.db")
    req = turn(words)
    raw = dict(facts=[], affect=reading(req, "care", confidence=.72).model_dump())
    trace = {}
    if basis:
        trace["care_review"] = basis
        raw["corroborated_event"] = "care"
    with core.store.transaction() as db:
        before = core.psy.state(db, req.profile_id)
        decision = grounded.settle(raw, req, snapshot(core, db, req), consent, trace)
        assert not decision.event and not decision.mind
        core.evidence(db, req, decision=decision)
        assert decision.testimony_recorded is save
        assert not decision.event_recorded and not decision.reflection_recorded
        assert core.psy.state(db, req.profile_id).relationship == before.relationship
        rows = core.store.list(db, req.profile_id)
        assert [r.event_quote for r in rows] == ([words] if save else [])
