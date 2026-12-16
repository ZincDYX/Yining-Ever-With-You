"""Produce repeatable rehearsal snapshots with the same state updater as the game."""
from datetime import datetime, timezone
import sys

from build import ROOT

sys.path.insert(0, str(ROOT / "agent/src"))
from yining_agent.dates import mood, outcome
from yining_agent.memory import MemoryStore
from yining_agent.psychology import Psychology


def simulate():
    cases = {
        "remember": ("recall",), "repeat": ("forgot",), "wrong": ("mistake",),
        "friend": ("我和朋友去吃飯",), "uncertain": ("我好像喜歡上別人了",),
        "repair": ("我好像喜歡上別人了", "我沒有喜歡別人"),
        "edge": ("我出軌了",), "end": ("我出軌了", "我出軌了"),
    }
    snapshots = {}
    now = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    store = MemoryStore(":memory:", lambda: now)
    psy = Psychology(store)
    with store.transaction() as db:
        for name, sequence in cases.items():
            def capture():
                state = psy.state(db, name)
                return dict(mood=mood(state), trust=state.relationship["trust"],
                            concern=state.relationship["cognitive_jealousy"], emotion=state.active_emotion)
            if name in ("remember", "repeat", "wrong"):
                store.observe(db, name, "scene", "turn", event_id="site", action_id="action", actor="yining",
                              target_id="book_01", action="inspect", participants=["yining", "player"],
                              world_revision=1, content="測試共同觀察", source_kind="mock_world")
            before = capture()
            for i, x in enumerate(sequence):
                event = x if x in ("recall", "forgot", "mistake") else None
                psy.react(db, name, "scene", str(i), "" if event else x, story_event=event)
            end = outcome(psy.state(db, name), store.list(db, name))
            after = capture()
            next_date = None
            if end != "goodbye":
                psy.react(db, name, "next", "next", "", story_event="overnight")
                next_date = capture()
            snapshots[name] = dict(before=before, after=after, next=next_date, ending=end)
    store.close()
    return snapshots
