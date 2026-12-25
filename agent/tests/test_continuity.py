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
