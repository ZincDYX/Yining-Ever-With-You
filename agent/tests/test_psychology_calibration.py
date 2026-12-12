"""Development-only sensitivity probe. No player data or API calls."""

import json
from datetime import datetime, timedelta, timezone

from yining_agent.memory import MemoryStore
from yining_agent.psychology import Psychology, PsychologyConfig
from yining_agent.psychology.models import DEFAULT


def test_recovery_sensitivity(tmp_path):
    """Hold exposure constant and vary only the affect time constant."""
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store = MemoryStore(tmp_path / "calibration.sqlite", clock=lambda: now)
    with store.transaction() as db:
        Psychology(store).react(db, "demo", "s", "t", "我故意違反了我們的約定")
        result = []
        for tau in [60, 240, 900]:
            raw = DEFAULT.model_dump()
            raw["time_seconds"]["affect"] = tau
            psy = Psychology(store, PsychologyConfig.model_validate(raw))
            for seconds in [0, 60, 300]:
                store.clock = lambda: now + timedelta(seconds=seconds)
                state = psy.state(db, "demo")
                result.append({
                    "tau": tau, "after": seconds, "anger": round(state.affect["anger"], 4),
                    "trust": round(state.relationship["trust"], 5),
                    "emotion": state.active_emotion, "strategy": psy.express(state).strategy,
                    "expression": psy.express(state).preset,
                })
    print(json.dumps(result))
    assert len({row["trust"] for row in result}) == 1
    minute = [row for row in result if row["after"] == 60]
    assert minute[0]["anger"] < minute[1]["anger"] < minute[2]["anger"]
    assert [row["emotion"] for row in minute] == ["neutral", "anger", "anger"]
    assert [row["strategy"] for row in minute] == ["listen", "pause", "state_boundary"]
    assert [row["expression"] for row in minute] == ["neutral", "neutral", "angry"]
    assert result[5]["emotion"] == "neutral" and result[-1]["emotion"] == "anger"
