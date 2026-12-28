"""Non-catalogue preferences need both literal evidence and note consent."""
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from test_episodes import app, ask, command, memories
from test_lived_experience import report
from yining_agent import adjudication, episodes, reading_recovery
from yining_agent.memory import MemoryStore, parse_statement
from yining_agent.memory.facts import OPEN_PREFERENCE, Claim
from yining_agent.memory.ledger import Assertion, apply, at


@pytest.fixture
def saved_preference(tmp_path):
    path = tmp_path / "private.db"
    with closing(MemoryStore(path)) as store, store.transaction() as db:
        req = SimpleNamespace(profile_id="case", session_id="live", turn_id="one", date_number=1,
                              input=SimpleNamespace(text="我喜歡燕麥奶。"))
        fact = Assertion("我", "飲品偏好", "燕麥奶", "add", note_domain="drink")
        assert apply(store, db, req, fact, consent=True) == "ADD"
    with closing(MemoryStore(path)) as store, store.transaction() as db:
        yield store, db


@pytest.mark.parametrize("text,op", [
    ("我喜欢乌龙茶", "ADD"),
    ("我也喜歡紅茶", "MERGE"),
    ("我更喜歡水", "UPDATE"),
    ("以前说错了，其实一直不喝茶", "CORRECT"),
    ("請忘掉我的飲料偏好", "DELETE"),
])
def test_classic_mode_cannot_overwrite_or_forget_a_private_preference(saved_preference, text, op):
    store, db = saved_preference
    records = store.properties(db, "case")
    claim = parse_statement(text)
    assert claim.operation == op
    assert store.learn(db, "case", "offline", "a", text) == "CLARIFY"
    assert store.learn(db, "case", "offline", "b", text, statement=claim, additional=True) == "CLARIFY"
    assert store.properties(db, "case") == records
    assert store.delete(db, "case", records[0].id)
    # A delayed replay cannot recreate a preference after explicit erasure.
    assert store.learn(db, "case", "offline", "a", text) == "CLARIFY"
    assert not store.properties(db, "case")


def test_classic_mode_distinguishes_other_profiles_domains_and_temporary_choices(saved_preference):
    store, db = saved_preference
    assert store.learn(db, "other", "offline", "a", "我喜歡紅茶") == "ADD"
    assert store.learn(db, "case", "offline", "a", "我喜歡小說") == "ADD"
    assert store.learn(db, "case", "offline", "b", "我想喝水") == "ADD"
    rows = store.properties(db, "case")
    assert {m.value for m in at(rows, "current")} == {"水", "小說"}
    assert {m.value for m in at(rows, "usual")} == {"燕麥奶", "小說"}
    assert store.learn(db, "case", "offline", "c", "請忘掉我的飲料偏好") == "CLARIFY"
    assert store.properties(db, "case") == rows


def test_legacy_edit_and_note_writers_cannot_modify_a_colliding_private_slot(saved_preference):
    store, db = saved_preference
    # Simulate a pre-fix save with two active values in one slot.
    old = store._preference(db, "case", "legacy", "t", "drink", "水", False, "ADD")
    rows = store.properties(db, "case")
    with pytest.raises(ValueError, match="invalid_memory_or_type"):
        store.correct(db, "case", old.id, "紅茶")
    assert store.remember_note(db, "case", "offline", "t", "drink", "我改喝紅茶", "UPDATE") == "CLARIFY"
    assert store.properties(db, "case") == rows


@pytest.mark.parametrize("domain,label,value", [
    ("music", "音乐偏好", "更喜欢合唱"),
    ("book", "閱讀偏好", "古代遊記"),
    ("drink", "飲品偏好", "冰鎮洛神花茶"),
])
def test_independently_reviewed_literal_is_retained_without_repair_or_prop(tmp_path, domain, label, value):
    path = tmp_path / "open.db"
    with app(path) as (client, model):
        report(model, subjects={"0": "我隊友", "1": "我"}, citations={"0": "u0", "1": "u1"}, direct=[1])
        model.source_vote = dict(owner="mixed", presentation="unspecified", disclosures=["u0", "u1"])
        trace, frames, _ = ask(client, model, f"我隊友在學攝影，我自己偏好{value}。", facts=[
            Claim("我隊友", "課程", "攝影", "add", ""),
            Claim("我", label, value, "add", "", domain)])
        assert trace["claims"] == ["confirmed", "confirmed"] and not trace.get("coverage_retry")
        assert trace["fact_results"] == ["ADD", "ADD"] and not frames[-1]["actions"]
        notes = [m for m in memories(client) if m["kind"] == "note"]
        assert len(notes) == 2 and all(not ("攝影" in m["content"] and value in m["content"]) for m in notes)
        assert all(m["kind"] != "preference" for m in memories(client))
        command(client, 1, "end")
    with app(path, 2) as (client, model):
        ask(client, model, "還記得我的喜好嗎？", day=2, who="question", recall=True,
            refs=["e0"], grounded="memory", spoken=f"你說過{value}。")
        for packet, player, teammate in ((model.packet, "我", "我隊友"),
                                         (model.actor_input, "玩家本人", "玩家的隊友")):
            evidence = list(packet["evidence"].values())
            assert any(r.get("subject") == player and r.get("value") == value for r in evidence)
            assert any(r.get("subject") == teammate and r.get("value") == "攝影" for r in evidence)


@pytest.mark.parametrize("failure", ["consent", "wrong_domain", "wrong_owner", "wrong_attribute", "no_direct",
                                      "no_citation", "not_in_text", "other_clause"])
def test_note_cannot_bypass_category_owner_or_evidence_checks(failure):
    with app(notes=failure != "consent") as (client, model):
        report(model)
        model.secondary.update({
            "wrong_owner": dict(subjects={"0": "他"}),
            "no_direct": dict(direct=[]),
            "no_citation": dict(citations={}),
            "other_clause": dict(citations={"0": "u1"}),
        }.get(failure, {}))
        value = "漫畫" if failure == "wrong_domain" else "打擊樂"
        label = "閱讀偏好" if failure == "wrong_attribute" else "音樂偏好"
        literal = "民謠" if failure == "not_in_text" else value
        ask(client, model, f"我喜歡{value}，其他的都還好。", facts=[Claim("我", label, literal, "add", "", "music")])
        assert not any(m["kind"] in ("note", "preference") for m in memories(client))


@pytest.mark.parametrize("opening,next_value", [("爵士樂", "管風琴"), ("室內樂", "古典樂"), ("民謠", "搖滾樂")])
def test_explicit_revisions_preserve_one_timeline_across_catalogue_boundary(tmp_path, opening, next_value):
    path = tmp_path / "timeline.db"
    with app(path) as (client, model):
        report(model)
        trace, _, _ = ask(client, model, f"我最愛{opening}。", facts=[
            Claim("我", "音樂偏好", opening, "add", "", "music")])
        assert trace["fact_results"] == ["ADD"]
        command(client, 1, "end")
    with app(path, 2) as (client, model):
        report(model)
        trace, _, _ = ask(client, model, f"我現在改喜歡{next_value}。", day=2, facts=[
            Claim("我", "音樂偏好", next_value, "update", "e0", "music")])
        assert trace["fact_results"] == ["UPDATE"]
        store = client.app.state.core.store
        with store.transaction() as db:
            rows = store.properties(db, "case")
        assert [r.value for r in at(rows, "current")] == [next_value]
        assert [r.value for r in at(rows, "former")] == [opening]
        assert [r.value for r in at(rows, "history")] == [next_value, opening]
        assert [r.value for r in at(rows, "day", 1)] == [opening]
        assert all(r.kind == "note" for r in rows if r.source_kind == OPEN_PREFERENCE)


@pytest.mark.parametrize("domain,attr", [("drink", "飲品偏好"), ("music", "音樂偏好")])
def test_an_unlinked_open_preference_cannot_retire_an_existing_scene_selection(domain, attr):
    with app() as (client, model):
        report(model)
        ask(client, model, "我喜歡綠茶。", facts=[Claim("我", "飲品偏好", "綠茶", "add", "", "drink")])
        value = "桂花釀" if domain == "drink" else "大樂團"
        ask(client, model, f"我喜歡{value}。", facts=[
            Claim("我", attr, value, "update", "" if domain == "drink" else "e0", domain)])
        assert [m["value"] for m in memories(client) if m["kind"] in ("note", "preference")] == ["綠茶"]


@pytest.mark.parametrize("domain,field,value,expected", [
    ("music", "運動偏好", "越野跑", True), ("book", "運動偏好", "划船", True),
    ("drink", "飲品偏好", "麥茶", False), ("music", "運動偏好", "爵士樂", False),
])
def test_update_preserves_an_existing_property_type_without_scene_authority(domain, field, value, expected):
    with app() as (client, model):
        report(model)
        ask(client, model, "我最喜歡打網球。", facts=[Claim("我", "運動偏好", "網球", "add", "")])
        report(model)
        _, frames, _ = ask(client, model, f"我現在最喜歡{value}。", facts=[
            Claim("我", field, value, "update", "e0", domain)])
        with client.app.state.core.store.transaction() as db:
            rows = client.app.state.core.store.properties(db, "case")
        assert [m.value for m in at(rows, "current")] == [value if expected else "網球"]
        assert all(m.kind == "note" and m.binding.attribute == "運動偏好" for m in rows)
        assert not frames[-1]["actions"]


@pytest.mark.parametrize("field,expected", [("運動偏好", "攀岩"), ("職業", "網球")])
def test_whole_source_grant_can_preserve_but_not_retype_an_existing_slot(field, expected):
    with app() as (client, model):
        report(model)
        ask(client, model, "我最喜歡打網球。", facts=[Claim("我", "運動偏好", "網球", "add", "")])
        model.secondary = dict(subjects={"0": "我"}, whole_source=True, coverage=True)
        _, frames, _ = ask(client, model, "我改變了喜好，現在最愛攀岩。", facts=[
            Claim("我", field, "攀岩", "update", "e0", "music")])
        with client.app.state.core.store.transaction() as db:
            rows = client.app.state.core.store.properties(db, "case")
        assert [m.value for m in at(rows, "current")] == [expected]
        assert all(m.kind == "note" and m.binding.attribute == "運動偏好" for m in rows)
        assert not frames[-1]["actions"]


@pytest.mark.parametrize("mismatch", [False, True])
def test_repair_keeps_existing_property_when_a_new_review_changes_its_domain(mismatch):
    with app() as (client, model):
        report(model, owner="我同學")
        model.source_vote = dict(owner="mixed", presentation="unspecified", disclosures=["u0", "u1"])
        complete = model._complete

        async def repair(job):
            policy = job["messages"][0]["content"]
            if policy.endswith(reading_recovery.FACTS_ONLY):
                return json.dumps(dict(who="self", confidence=.97, new_facts=[
                    Claim("我", "音樂偏好", "電子樂", "add", "", "music"),
                    Claim("我同學", "學習近況", "進階" if mismatch else "速寫", "add", "", "experience")]))
            if policy.startswith(episodes.BOUNDARY + adjudication.FACT_BINDINGS):
                return json.dumps(dict(rows=[[0, "我", 1, 1, True], [1, "我同學", 0, 0, False]]))
            return await complete(job)

        model._complete = repair
        trace, _, _ = ask(client, model, "我同學在進階班學速寫，我喜歡電子樂。", facts=[
            Claim("我同學", "課程", "速寫", "add", "")])
        notes = [m for m in memories(client) if m["kind"] == "note"]
        assert any("課程" in m["content"] and "速寫" in m["content"] for m in notes)
        assert all("進階" not in m["content"] for m in notes)
        assert any("電子樂" in m["content"] for m in notes) == (not mismatch)
        assert bool(trace.get("coverage_recovered")) == (not mismatch)
