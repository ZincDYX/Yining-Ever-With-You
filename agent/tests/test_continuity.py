"""Cross-visit invariants with actual SQLite and deterministic model proposals."""
from datetime import datetime, timedelta, timezone

from yining_agent.memory import MemoryStore
from yining_agent.psychology.service import Psychology


def test_checkpoint_matches_complete_replay_across_rollback_correction_and_time():
    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store = MemoryStore(":memory:", clock=lambda: stamp)
    psy = Psychology(store)
    with store.transaction() as db:
        def compare():
            events = psy.events(db, "p")
            state = psy.updater.initial(events[0].timestamp if events else stamp)
            for event in events:
                state = psy.updater.apply(state, event)
            assert psy.state(db, "p") == psy.updater.decay(state, stamp)

        for n in range(72):
            kind = ("care", "mistake", "apology", "uncertainty", "overnight", "promise")[n % 6]
            psy.react(db, "p", "s", str(n), "", story_event=kind)
            stamp += timedelta(seconds=7)
        compare()
        before = psy.state(db, "p")
        db.execute("SAVEPOINT preview")
        psy.react(db, "p", "s", "test", "", story_event="breach")
        compare()
        db.execute("ROLLBACK TO preview")
        db.execute("RELEASE preview")
        assert psy.state(db, "p") == before
        store.delete(db, "p", before.source_event_ids[0])
        compare()
        stamp += timedelta(hours=4)
        compare()
        assert not psy.state(db, "other").source_event_ids
        compare()
        store.clear(db, "p")
        compare()


def test_pending_commitments_are_independent_and_use_verified_evidence():
    from yining_agent.psychology.service import unresolved
    store = MemoryStore(":memory:")
    psy = Psychology(store)
    with store.transaction() as db:
        def pending():
            return [item["target"] for item in unresolved(store.list(db, "p")) if item["event"] == "promise"]

        def on_book(action, target, token):
            store.observe(db, "p", "s", token, event_id=token, action_id=token, actor="yining",
                          target_id=target, action=action, participants=["player", "yining"],
                          world_revision=1, content="共同看書")

        psy.react(db, "p", "s", "a", "", story_event="promise", topic="next_book_01")
        psy.react(db, "p", "s", "b", "", story_event="promise", topic="next_book_02")
        on_book("inspect", "book_01", "early")
        psy.react(db, "p", "s2", "night", "", story_event="overnight")
        on_book("look_at", "book_01", "glance")
        on_book("point_at", "book_01", "point")
        assert pending() == ["next_book_02", "next_book_01"]
        on_book("inspect", "book_01", "read")
        assert pending() == ["next_book_02"]
        on_book("inspect", "book_01", "read_again")
        assert pending() == ["next_book_02"]
        on_book("inspect", "book_02", "other")
        assert pending() == []


def test_repair_preserves_other_open_concern_and_deletion_reopens():
    from yining_agent.psychology.service import unresolved
    store = MemoryStore(":memory:")
    psy = Psychology(store)
    with store.transaction() as db:
        for n, label in enumerate(("breach", "overnight", "mistake", "apology")):
            psy.react(db, "p", "s", str(n), "", story_event=label)
        assert [e["event"] for e in unresolved(store.list(db, "p"))] == ["breach"]
        store.delete(db, "p", store.list(db, "p")[0].id)
        assert [e["event"] for e in unresolved(store.list(db, "p"))] == ["mistake", "breach"]


def test_relief_at_an_admission_cannot_raise_reliability():
    from yining_agent.memory.models import Feeling

    store = MemoryStore(":memory:")
    psy = Psychology(store)
    with store.transaction() as db:
        before = psy.state(db, "p")
        psy.react(db, "p", "s", "1", "", story_event="breach")
        event = psy.events(db, "p")[0]
        emotion = Feeling(joy=0, anger=0, sadness=2, anxiety=0, calmness=0,
                          persistence=5, closeness=0, relief=4)
        mixed = event.model_copy(update=dict(goal_congruence=.8, evaluated=True, feeling=emotion))
        after = psy.updater.apply(before, mixed)
        assert after.relationship["trust"] == before.relationship["trust"]
        assert after.affect["relief"] > before.affect["relief"]
        assert after.affect["sadness"] > before.affect["sadness"]
        loss = psy.updater.apply(before, mixed.model_copy(update={"goal_congruence": -.8}))
        assert loss.relationship["trust"] < before.relationship["trust"]
