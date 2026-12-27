"""A voice-only retry may complete the current reply without replaying a turn."""
import json
from types import SimpleNamespace

import pytest

from yining_agent import coordinator, semantic, working
from yining_agent.contracts import ROOT, Presentation, TurnRequest
from yining_agent.memory import MemoryStore


LINE = "好呀。带上小猫🐈一起去。"


@pytest.fixture
def replay():
    store = MemoryStore(":memory:")
    coordinator.migrate(store)
    try:
        with store.transaction() as db:
            req = TurnRequest.model_validate_json((ROOT / "protocols/turn.json").read_bytes())
            history = working.WorkingSet()
            history.add(req, SimpleNamespace(speech_before=LINE), semantic.Decision())
            db.execute("""INSERT INTO turns VALUES (?,?,?,?,?,'done',0,?,NULL,?)""",
                       (req.profile_id, req.session_id, req.turn_id, req.request_id, "",
                        json.dumps({"speech_before": LINE}), req.date_number))
            receipt = Presentation(profile_id=req.profile_id, session_id=req.session_id,
                                   turn_id=req.turn_id, characters=len(LINE), complete=True)
            yield history, req, receipt, db
    finally:
        store.close()


@pytest.mark.parametrize("prefix", [0, 3])
@pytest.mark.parametrize("persist", [True, False])
def test_replay_upgrades_only_once_and_preserves_the_proposed_line(replay, prefix, persist):
    history, req, complete, db = replay
    target = db if persist else None
    cut = complete.model_copy(update=dict(characters=prefix, complete=False))
    assert history.present(cut, target)
    assert history.view(req)[0]["recent"][-1]["yining"] == LINE[:prefix]
    assert not history.extend(req, "新增的內容")
    assert not history.present(cut, target)
    for wrong in (dict(turn_id="other"), dict(session_id="other"), dict(profile_id="other"),
                  dict(characters=len(LINE) - 1), dict(characters=len(LINE) + 1)):
        assert not history.present(complete.model_copy(update=wrong), target)
    assert history.present(complete, target)
    writes = db.total_changes
    assert not history.present(complete, target)
    assert not history.present(cut, target)
    assert db.total_changes == writes
    assert db.execute("SELECT COUNT(*) FROM delivered").fetchone()[0] == int(persist)
    assert history.view(req)[0]["recent"][-1] == dict(player=req.input.text, yining=LINE, cut=False)


@pytest.mark.parametrize("changed", ["replaced", "cancelled", "pending", "newer", "forgotten", "expired"])
def test_replay_cannot_revive_a_stale_or_different_plan(replay, monkeypatch, changed):
    history, req, complete, db = replay
    assert history.present(complete.model_copy(update=dict(characters=0, complete=False)), db)
    if changed == "replaced":
        db.execute("UPDATE turns SET plan=?", (json.dumps({"speech_before": "啊" * len(LINE)}),))
    elif changed == "cancelled":
        db.execute("UPDATE turns SET status='cancelled'")
    elif changed == "pending":
        db.execute("""INSERT INTO turns VALUES (?,?, 'newer','another','', 'pending',1,NULL,NULL,?)""",
                   (req.profile_id, req.session_id, req.date_number))
    elif changed == "newer":
        history.add(req.model_copy(update=dict(turn_id="newer")),
                    SimpleNamespace(speech_before="另一句"), semantic.Decision())
    elif changed == "forgotten":
        history.forget(req.profile_id)
    else:
        clock = working.monotonic()
        monkeypatch.setattr(working, "monotonic", lambda: clock + 1801)
    assert not history.present(complete, db)
    assert not db.execute("SELECT 1 FROM delivered").fetchone()
