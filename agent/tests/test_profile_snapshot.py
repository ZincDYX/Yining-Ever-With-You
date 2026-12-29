"""Exercise SQLite and the real coordinator with deterministic, already-reviewed inputs."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from yining_agent import agenda, dates
from yining_agent.coordinator import Coordinator
from yining_agent.memory import MemoryStore
from yining_agent.memory.ledger import Assertion, apply
from yining_agent.memory.models import Feeling, Perspective
from yining_agent.psychology.service import open_issues
from yining_agent.semantic import Decision


NOW = datetime(2026, 6, 4, tzinfo=timezone.utc)


def coordinator(path):
    store = MemoryStore(path, clock=lambda: NOW)
    return Coordinator(store, SimpleNamespace(notes=True), "FullSystem", "unity")


def turn(key, *, day=1):
    return SimpleNamespace(profile_id="p", session_id=f"visit{day}", date_number=day, turn_id=key,
                           input=SimpleNamespace(source="text", text=""))


def mind(*, page="none"):
    feeling = Feeling(joy=-1, sadness=4, anger=1, anxiety=2, calmness=-1, persistence=4, closeness=-1)
    return Perspective(date=1, relevance=.9, intensity=.7, valence=-.3, certainty=1, coping=.4,
                       agency=.8, reserve=.1, threat=.6, reliability=-4, feeling=feeling,
                       page_choice=page, belief="", goal="继续聊", open_question="")


def test_expiry_uses_one_instant_for_both_the_fact_and_its_derived_text(tmp_path):
    core = coordinator(tmp_path / "expiry.db")
    store = core.store
    with store.transaction() as db:
        choice = Assertion("我", "飲品", "紅茶", "temporary", category="drink")
        apply(store, db, turn("choice"), choice, True)
        core.evidence(db, turn("affect"), decision=Decision(episode=True, event="mistake", mind=mind()))
        expires = store.properties(db, "p")[0].expires_at
        times = iter([expires - timedelta(microseconds=1), expires])
        store.clock = lambda: next(times)
        before = core.psy.snapshot(db, "p")
        after = core.psy.snapshot(db, "p")
        assert any(m.kind == "preference" for m in before.current)
        assert any(m.perspective and m.perspective.goal for m in before.current)
        assert not any(m.kind == "preference" for m in after.current)
        assert not any(m.perspective and m.perspective.goal for m in after.current)
        assert before.state.relationship == after.state.relationship


def test_event_and_reflection_apply_once_without_replaying_the_prefix(tmp_path, monkeypatch):
    path = tmp_path / "once.db"
    core = coordinator(path)
    with core.store.transaction() as db:
        core.psy.react(db, "p", "earlier", "a", "", story_event="care")
        applied = []
        advance = core.psy.updater.apply

        def observe(state, event):
            applied.append((event.kind, event.evaluated))
            return advance(state, event)

        monkeypatch.setattr(core.psy.updater, "apply", observe)
        decision = Decision(event="mistake", episode=True, mind=mind())
        _, saved, _ = core.evidence(db, turn("a"), decision=decision)
        _, duplicate, _ = core.evidence(db, turn("a"), decision=decision)
        assert applied == [("mistake", True)]
        assert duplicate == saved
        assert sum(m.kind == "reflection" for m in core.store.list(db, "p")) == 1
        db.execute("DELETE FROM mem_snapshots WHERE profile_id='p'")
    reopened = coordinator(path)
    with reopened.store.transaction() as db:
        assert reopened.psy.snapshot(db, "p").state == saved


@pytest.mark.parametrize("addressed,recent,guarded", [("betrayal", "mistake", True),
                                                      ("breach", "betrayal", False)])
def test_delivery_agenda_and_pending_history_use_the_same_parent(tmp_path, addressed, recent, guarded):
    core = coordinator(tmp_path / "parent.db")
    with core.store.transaction() as db:
        origin = core.psy.record(db, "p", "s", "first", "", story_event=addressed)
        intervening = core.psy.record(db, "p", "s", "next", "", story_event=recent)
        decision = Decision(episode=True, event="apology", parent=origin.id)
        _, _, expression = core.evidence(db, turn("later", day=2), decision=decision)
        view = core.psy.snapshot(db, "p")
        statuses = {m.id: info["status"] for m, info in agenda.events(view.current, True)}
        assert statuses[origin.id] == "acknowledged"
        assert [m.id for m in open_issues(view.current)] == [intervening.id]
        assert (expression.strategy == "guarded_repair") is guarded


def test_cross_visit_choice_survives_bounded_reflection_history_and_blind_read_is_empty(tmp_path):
    core = coordinator(tmp_path / "page.db")
    with core.store.transaction() as db:
        core.evidence(db, turn("page"), decision=Decision(episode=True, mind=mind(page="revise")))
        for number in range(15):
            core.evidence(db, turn(str(number)), decision=Decision(episode=True, mind=mind()))
        view = core.psy.snapshot(db, "p")
        assert len(view.current) < len(core.store.list(db, "p"))
        assert dates.edition(view.current, 2) == "revise"
        blind = core.psy.snapshot(db, "p", blind=True)
        assert not blind.rows and not blind.state.source_event_ids
        assert core.psy.snapshot(db, "p") == view
