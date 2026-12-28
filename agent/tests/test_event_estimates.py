"""Event evidence, reviewed emotional changes and duration are distinct claims."""
import json

import pytest

from test_affect_reassessment import instrument
from test_episodes import app, ask, command, memories, state
from yining_agent import agenda, episodes
from yining_agent.psychology.service import unresolved


@pytest.mark.parametrize("named", [True, False])
def test_reviewed_shift_survives_an_invalid_duration_without_guesses(tmp_path, named):
    path = tmp_path / "independent.sqlite"
    with app(path) as (client, model):
        ask(client, model, "我还挺喜欢我们一起散步的。", event="care")
        before = state(client)
        feeling = [-3, 5, 8, 6, -3, -4, -6, -2]
        if named:
            feeling = dict(zip(episodes.AffectFields._fields, feeling))
        model.reappraisal = dict(appraisal=[9, -6, 9, 8, 3, 8, 8, 5], feeling=feeling, reliability=-5)
        trace, _, req = ask(client, model, "这半年我瞒着你和同事在约会。", event="betrayal",
                            update=dict(appraisal=[9, -7, 9, 6, 3, 0, 9, 3]))
        assert trace["affect_reassessment"] == "accepted"
        assert trace["affect_abstained"] == ["persistence"]
        assert model.review_input["candidate"]["feeling"]["persistence"] is None
        assert not trace.get("affect_unavailable")
        stored = next(m["perspective"] for m in memories(client)
                      if m["turn_id"] == req["turn_id"] and m.get("perspective"))
        assert stored["feeling"]["persistence"] is None and stored["feeling"]["sadness"] == 8
        after = state(client)
        assert after["persistence"] == before["persistence"] > 0
        assert after["relationship"]["trust"] < before["relationship"]["trust"]
        assert after["affect"]["sadness"] > before["affect"]["sadness"]
        assert client.post("/v1/turns", json=req).status_code == 200
        assert state(client)["relationship"] == after["relationship"]
    with app(path, day=0) as (client, _):
        core = client.app.state.core
        with core.store.transaction() as db:
            db.execute("DELETE FROM mem_snapshots WHERE profile_id='case'")
        assert state(client)["relationship"] == after["relationship"]
        assert state(client)["persistence"] == after["persistence"]


def test_missing_assessment_can_be_recovered_only_after_independent_event_review():
    with app() as (client, model):
        complete = model._complete
        repairs = []

        async def fail_first_repair(job):
            if "只重新評估" in job["messages"][0]["content"]:
                repairs.append(json.loads(job["messages"][-1]["content"]))
                if len(repairs) == 1:
                    return "{}"
            return await complete(job)

        model._complete = fail_first_repair
        trace, _, _ = ask(client, model, "这阵子我想和你分开一段时间。", event="breakup",
                          update=dict(appraisal=None))
        assert len(repairs) == 2 and repairs[1]["confirmed_event"] == "breakup"
        assert trace["affect_retry_reason"] == "missing_fields"
        assert trace["affect_reassessment"] == "accepted"
        assert trace["affect_status"] == "accepted" and not trace.get("affect_unavailable")
        assert state(client)["affect"]["sadness"] > 0
        assert sum(m["value"] == "breakup" for m in memories(client)) == 1


@pytest.mark.parametrize("consent,extra", [(True, ""), (False, ""), (True, "后来，" * 32)],
                         ids=["consented", "disabled", "oversized"])
def test_confirmed_event_does_not_need_a_psychological_estimate_for_recall(tmp_path, consent, extra):
    path = tmp_path / "testimony.sqlite"
    words = extra + "上个月我开始和合唱团的学长交往了。"
    expected = words if consent and len(words) <= 96 else ""
    with app(path, notes=consent) as (client, model):
        instrument(model, failure="timeout")
        trace, _, _ = ask(client, model, words, event="betrayal")
        assert trace["affect_unavailable"]
        assert not any(m.get("perspective") for m in memories(client))
        command(client, 1, "end")
    with app(path, notes=consent, day=2) as (client, model):
        ask(client, model, "上次我告诉你那件事，记得吗？", who="question", day=2)
        for packet in (model.packet, model.actor_input, model.review_input):
            item = next(v for v in packet["evidence"].values() if v.get("event") == "betrayal")
            assert item["玩家原話"] == expected and item["day"] == 1
            assert item["actor"] == "玩家"
        core = client.app.state.core
        with core.store.transaction() as db:
            rows = core.store.list(db, "case")
            row = next(m for m in rows if m.value == "betrayal")
            assert row.event_quote == expected
            assert all(not e["source"] for _, e in agenda.events(rows, False))
            assert unresolved(rows, notes=True)[0]["source"] == (expected or row.content)
            assert unresolved(rows, notes=False)[0]["source"] == row.content
            assert core.store.delete(db, "case", row.id)
            assert not agenda.events(core.store.list(db, "case"), True)


@pytest.mark.parametrize("bad", [[-3, 4, 15, 8, -4, -3, 4, 1], [0, 1, 1, 1, 1, -1, 1]])
def test_invalid_mandatory_axes_never_turn_into_authority(bad):
    with app() as (client, model):
        initial = state(client)
        instrument(model)
        model.reappraisal = dict(appraisal=[9, -6, 9, 8, 3, 8, 8, 5], feeling=bad, reliability=-5)
        trace, _, _ = ask(client, model, "我和同事瞒着你在一起了。", event="betrayal")
        assert trace["affect_unavailable"] and not trace.get("affect_abstained")
        assert state(client)["relationship"] == initial["relationship"]
        assert state(client)["affect"] == initial["affect"]
