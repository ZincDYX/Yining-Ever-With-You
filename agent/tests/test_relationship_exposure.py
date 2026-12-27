"""Exercise the live turn contract with controlled model votes and SQLite."""
import pytest

from test_episodes import app, ask, command, memories, state
from yining_agent import perspective
from yining_agent.memory.context import directory
from yining_agent.memory.models import MemoryRecord
from yining_agent.psychology.service import _timeline


@pytest.mark.parametrize("primary,review,expected,source", [
    (8, 6, 8, "appraisal"),
    (0, 4, 4, "independent_review"),
    (0, 0, 7, "adverse_appraisal"),
    (0, None, 7, "adverse_appraisal"),
    (0, True, 7, "adverse_appraisal"),
    (0, 10, 7, "adverse_appraisal"),
])
def test_only_the_exposure_channel_is_repaired(primary, review, expected, source):
    with app() as (client, model):
        model.secondary = {"threat_review": review}
        changes = [-4, 0, 3, 2, -2, 4, -1, 2]
        trace, _, _ = ask(client, model, "从上个月起我一直在跟另外的人谈恋爱。", event="betrayal",
                          update=dict(appraisal=[8, -6, 9, 7, 4, 5, primary, 3],
                                      feeling=changes, reliability=-7))
        assert "threat" not in model.review_input["candidate"]["appraisal"]
        assessment = trace["threat_assessment"]
        assert (assessment["selected"], assessment["source"]) == (expected, source)
        evaluation = next(item["perspective"] for item in memories(client) if item.get("perspective"))
        assert evaluation["threat"] == expected / 9
        assert evaluation["feeling"]["relief"] == 2 and evaluation["feeling"]["anger"] == 0
        assert evaluation["reliability"] == -7
        result = state(client)
        risk = expected / 9 * (5 / 9) * (8 / 9)
        assert result["relationship"]["cognitive_jealousy"] == pytest.approx(.05 + .27 * .78 * risk)
        assert result["relationship"]["emotional_jealousy"] > .05
        assert result["affect"]["anger"] == 0


@pytest.mark.parametrize("relevance,intensity", [(0, 8), (9, 0)])
def test_inconsistent_zero_weights_get_new_appraisal_before_storage(relevance, intensity):
    with app() as (client, model):
        trace, _, _ = ask(client, model, "跟你交往的同时我也在跟其他人谈恋爱。", event="betrayal",
                          update=dict(appraisal=[relevance, -5, 9, 6, 4, intensity, 0, 5]))
        assert trace["affect_conflict"] == "inconsistent_weight"
        assert trace["affect_reassessment"] == "accepted"
        assert trace["threat_assessment"]["selected"] > 0
        assert state(client)["relationship"]["emotional_jealousy"] > .05


def test_confirmed_presence_does_not_force_subjective_distress():
    with app() as (client, model):
        baseline = state(client)
        trace, _, _ = ask(client, model, "我确实瞒着你跟别人交往了。", event="betrayal",
                          update=dict(appraisal=[9, 0, 9, 7, 5, 0, 0, 8], feeling=[0] * 8, reliability=0))
        assert trace["threat_assessment"]["source"] == "exposure_only"
        assert trace["threat_assessment"]["selected"] == 1
        assert state(client)["affect"] == baseline["affect"]
        assert state(client)["relationship"] == baseline["relationship"]


def test_rejected_assessment_is_unknown_even_if_review_proposed_a_score(tmp_path):
    path = tmp_path / "no-mind.sqlite"
    with app(path) as (client, model):
        before = state(client)
        model.secondary = dict(mind=False, threat_review=8)
        trace, _, _ = ask(client, model, "我一直没说，我和同组的人也在谈恋爱。", event="betrayal")
        assert trace["story_event"] == "betrayal"
        assert trace["affect_status"] == "review_rejected" and trace["affect_unavailable"]
        assert trace["threat_assessment"]["selected"] is None
        assert trace["threat_assessment"]["source"] == "unassessed"
        assert not any(row.get("perspective") for row in memories(client))
    with app(path, day=0) as (client, _):
        core = client.app.state.core
        with core.store.transaction() as db:
            event = core.psy.events(db, "case")[-1]
            assert event.kind == "betrayal" and event.requires_appraisal
            assert not event.evaluated and event.perceived_threat is None
        assert state(client)["relationship"] == before["relationship"]
        assert state(client)["affect"] == before["affect"]


def test_approved_zero_risk_is_different_from_missing():
    with app() as (client, model):
        trace, _, _ = ask(client, model, "我们分开一阵子吧。", event="breakup",
                          update=dict(appraisal=[8, -7, 9, 5, 4, 7, 0, 2]))
        assert trace["affect_status"] == "accepted" and not trace.get("affect_unavailable")
        core = client.app.state.core
        with core.store.transaction() as db:
            event = core.psy.events(db, "case")[-1]
            assert event.evaluated and event.perceived_threat == 0


@pytest.mark.parametrize("speaker,event,text", [
    ("self", "none", "以后早餐我想改喝豆浆。"),
    ("self", "breakup", "我觉得我们还是分开吧。"),
    ("self", "care", "你才是我最想见的人。"),
    ("other", "none", "我表姐最近在谈恋爱。"),
    ("question", "none", "你还记得之前那件事吗？"),
])
def test_bad_scores_cannot_create_new_relationship_evidence(speaker, event, text):
    with app() as (client, model):
        model.secondary = {"threat_review": 9}
        trace, _, _ = ask(client, model, text, who=speaker, event=event)
        assert trace["threat_assessment"]["selected"] == 0
        assert trace["relationship_delta"]["cognitive_jealousy"] == 0
        assert trace["relationship_delta"]["emotional_jealousy"] == 0
        assert all(not r["perspective"]["threat"] for r in memories(client) if r.get("perspective"))


def test_second_rating_cannot_overrule_a_refusal_or_reclassify_attraction():
    with app() as (client, model):
        base = state(client)["relationship"]
        model.secondary = dict(threat_review=9, recipient="other")
        trace, _, _ = ask(client, model, "他好像瞒着女友有了别人。", event="betrayal")
        assert not trace["story_event"] and state(client)["relationship"] == base
        target = dict(affection_target="third_party", target_span="社长")
        model.secondary = dict(target, threat_review=5)
        trace, _, _ = ask(client, model, "我发现我喜欢上了社长。", event="attraction",
                          update=dict(target, appraisal=[9, -6, 7, 4, 4, 8, 0, 3]))
        assert trace["threat_assessment"]["selected"] == 5
        assert trace["relationship_delta"]["trust"] == 0
        assert trace["relationship_delta"]["cognitive_jealousy"] > 0
        assert any(row["value"] == "attraction" and row["status"] == "unconfirmed"
                   for row in memories(client))


def test_bound_exposure_survives_reopen_without_counting_a_recollection_twice(tmp_path):
    path = tmp_path / "visits.sqlite"
    with app(path) as (client, model):
        model.secondary = {"threat_review": 6}
        _, _, req = ask(client, model, "我们交往期间我还有个对象。", event="betrayal",
                        update=dict(appraisal=[8, -7, 8, 7, 1, 8, 0, 5]))
        after = state(client)["relationship"]
        assert after["cognitive_jealousy"] > .05
        assert client.post("/v1/turns", json=req).status_code == 200
        assert state(client)["relationship"] == after
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        assert state(client)["relationship"] == after
        ask(client, model, "我上次告诉过你的那些话，还记得吗？", day=2, who="question")
        assert state(client)["relationship"] == after


def test_streaming_vector_does_not_leak_the_proposed_threat_to_the_reviewer():
    packet = dict(player="", source="text", senses={}, pointing="", objects=[],
                  evidence={}, state={}, continuity=dict(opportunities=[]))
    original = dict(appraisal=[9, -8, 8, 8, 3, 9, 5, 4])
    view = perspective.input_review(packet, original)
    assert view["candidate"]["appraisal"] == [9, -8, 8, 8, 3, 9, None, 4]
    assert original["appraisal"][6] == 5


@pytest.mark.parametrize("parent,repairs", [("breach", False), ("betrayal", True)])
def test_apology_changes_jealousy_only_for_the_correct_event(tmp_path, parent, repairs):
    path = tmp_path / "two-issues.sqlite"
    with app(path) as (client, model):
        ask(client, model, "我背着你又找了一个对象。", event="betrayal")
        ask(client, model, "我没守约，故意不去交报名表。", event="breach")
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        old = state(client)
        core = client.app.state.core
        words = "我为没去交报名表道歉。" if parent == "breach" else "我为和别人交往的事向你道歉。"
        with core.store.transaction() as db:
            view = directory(db, "case", core.store.list(db, "case"), words, 2, True, core.store.now())
            ref = next(k for k, m in view.evidence.items() if m.get("event") == parent)
        trace, _, _ = ask(client, model, words, day=2, event="apology", link=ref,
                          update=dict(appraisal=[8, 5, 9, 8, 4, 7, 0, 3], feeling=[1, -3, 0, -2, 2, 5, 1, 7]))
        assert trace["apology_repairs_threat"] is repairs
        new = state(client)
        assert new["affect"]["relief"] > old["affect"]["relief"]
        assert new["relationship"]["trust"] == old["relationship"]["trust"]
        for axis in ("cognitive_jealousy", "emotional_jealousy"):
            if repairs:
                assert new["relationship"][axis] < old["relationship"][axis]
            else:
                assert new["relationship"][axis] == old["relationship"][axis]
        with core.store.transaction() as db:
            # A full replay and incremental materialization agree after restart.
            assert core.psy.events(db, "case")[-1].repairs_threat is repairs
            rows = [record.model_dump() for record in core.store.list(db, "case")]
            for row in rows:
                if row["perspective"]:
                    row["perspective"].pop("repairs_threat")
            legacy = _timeline([MemoryRecord.model_validate(row) for row in rows])
            assert legacy[-1].repairs_threat is None
            db.execute("DELETE FROM mem_snapshots WHERE profile_id='case'")
            assert core.psy.state(db, "case").relationship == pytest.approx(new["relationship"])
