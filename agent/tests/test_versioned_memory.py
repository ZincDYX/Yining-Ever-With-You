import json
import sqlite3

import pytest
from pydantic import ValidationError

from test_episodes import app, ask, command, memories
from yining_agent import episodes
from yining_agent.memory import MemoryRecord, MemoryStore
from yining_agent.memory.db import _MIGRATIONS
from yining_agent.memory.ledger import at
from yining_agent.psychology.service import Psychology


def test_upgrade_populated_v2_database_and_detect_corrupted_projection(tmp_path):
    file = tmp_path / "original.db"
    store = MemoryStore(":memory:")
    with store.transaction() as db:
        store.learn(db, "case", "a", "one", "我喜歡紅茶")
        record = store.list(db, "case")[0].model_dump(mode="json")
    for key in ("entry", "binding"):
        record.pop(key)
    record["schema_version"] = 1
    with sqlite3.connect(file) as db:
        db.execute("CREATE TABLE mem_schema(version INTEGER PRIMARY KEY)")
        for i, migration in enumerate(_MIGRATIONS[:2], 1):
            for sql in migration:
                db.execute(sql)
            db.execute("INSERT INTO mem_schema VALUES(?)", (i,))
        db.execute("INSERT INTO mem_profiles VALUES('case')")
        db.execute("INSERT INTO mem_sessions VALUES('case','a')")
        db.execute("INSERT INTO mem_records VALUES(?,?,?,?)", (record["id"], "case", "a", json.dumps(record)))
    migrated = MemoryStore(file)
    with migrated.transaction() as db:
        row = migrated.list(db, "case")[0]
        assert row.schema_version == 2 and row.entry.value == "紅茶"
        assert row.entry.source.turn == "one" and row.entry.subject_id == "player"
        invalid = row.model_dump()
        invalid["entry"]["value"] = "咖啡"
        with pytest.raises(ValidationError):
            MemoryRecord.model_validate(invalid)
        plan = db.execute("EXPLAIN QUERY PLAN SELECT id FROM mem_records WHERE profile_id=? "
                          "AND json_extract(payload,'$.entry.subject_id')=? AND json_extract(payload,'$.entry.attribute')=?",
                          ("case", "player", "drink"))
        assert "mem_subject" in str([tuple(r) for r in plan])


@pytest.mark.parametrize("domain,key,value,canonical", [
    ("drink", "饮用选择", "绿茶", "綠茶"),
    ("music", "最爱的唱片类型", "爵士", "爵士樂"),
    ("book", "读物类型", "漫画", "漫畫"),
])
def test_named_claims_use_identifiers_not_attribute_wording(domain, key, value, canonical):
    with app(notes=False) as (c, m):
        claim = dict(subject="我", attribute=key, domain=domain, value=value, operation="add", previous="")
        tr, _, _ = ask(c, m, "我喜欢" + value, facts=[claim])
        assert tr["fact_results"] == ["ADD"]
        memory = next(x for x in memories(c) if x["kind"] == "preference")
        assert memory["entry"]["attribute"] == domain
        assert memory["entry"]["value"] == canonical
        assert m.review_input["candidate"]["facts"] == [claim]


@pytest.mark.parametrize("confidence,permission,kind", [(.72, True, "recommend"),
                                                             (.95, False, "recommend"), (.95, True, "none")])
def test_a_critic_cannot_grant_or_override_gesture_permission(confidence, permission, kind):
    with app() as (c, m):
        ask(c, m, "我喜歡水", facts=[("我", "飲品", "水", "add", "")])
        m.secondary = {"action": permission}
        m.request = kind
        _, frames, _ = ask(c, m, "幫我挑一杯。", action="recommend", spoken="喝水吧。",
                           refs=["e0"], recall=True, grounded="memory", update={"confidence": confidence})
        assert not frames[0]["actions"]


def test_editor_preserves_valid_date_and_old_value_is_not_history(tmp_path):
    file = tmp_path / "edit.db"
    with app(file) as (c, m):
        ask(c, m, "我喜歡紅茶", facts=[("我", "飲品", "紅茶", "add", "")])
    store = MemoryStore(file)
    with store.transaction() as db:
        pref = next(r for r in store.list(db, "case") if r.kind == "preference")
        corrected = store.correct(db, "case", pref.id, "水")
        rows = at(store.list(db, "case", history=True), "day", 1)
        assert [m.id for m in rows if m.kind == "preference"] == [corrected.id]
        assert corrected.entry.subject_id == pref.entry.subject_id
        assert corrected.entry.source.session == "editor"


def test_durable_snapshot_resumes_and_rewinds_after_removal(tmp_path, monkeypatch):
    file = tmp_path / "events.db"
    with app(file) as (c, m):
        ask(c, m, "我這次臨時爽約了。", event="breach")
    store = MemoryStore(file)
    psy = Psychology(store)
    with store.transaction() as db:
        assert db.execute("SELECT COUNT(*) FROM mem_snapshots").fetchone()[0] == 1
        original = psy.updater.apply
        monkeypatch.setattr(psy.updater, "apply", lambda *a: pytest.fail("unexpected replay"))
        before = psy.state(db, "case")
        monkeypatch.setattr(psy.updater, "apply", original)
        event = next(r for r in store.list(db, "case") if r.kind == "relationship")
        store.delete(db, "case", event.id)
        assert db.execute("SELECT COUNT(*) FROM mem_snapshots").fetchone()[0] == 0
        assert psy.state(db, "case").relationship["trust"] > before.relationship["trust"]
        store.clear(db, "case")
        assert not psy.state(db, "case").source_event_ids

def test_timeout_and_unavailable_target_cannot_commit_a_world_event_and_next_turn_recovers():
    with app() as (client, model):
        normal = model.events

        async def interrupted(job):
            if job["messages"][0]["content"].startswith(episodes.READ):
                yield await model._complete(job)
            else:
                raise TimeoutError

        model.events = interrupted
        trace, frames, _ = ask(client, model, "我們看看窗外吧。", action="inspect", target="book_01")
        assert trace["error"] == "timeout" and not frames[-1]["actions"]
        model.events = normal
        trace, frames, _ = ask(client, model, "櫃子上有望遠鏡嗎？", action="inspect",
                               target="unavailable_prop", spoken="我沒看到耶。")
        assert not frames[-1]["actions"] and not any(m["kind"] == "episode" for m in memories(client))
        trace, frames, _ = ask(client, model, "那就聊聊天。", spoken="好啊，想聊什麼？")
        assert not trace["error"] and frames[-1]["speech_before"] == "好啊，想聊什麼？"


def test_named_and_legacy_psychology_decode_to_identical_values():
    raw = dict(who="self", confidence=.96, event="none", facts=[], recall=False, reliability=0,
               appraisal=[5, -2, 3, 1, 6, 2, 1, 0], feeling=[1, 0, 0, -1, 2, 3, 2, 4])
    original = episodes.decode(json.dumps(raw), {})
    packet = original.model_dump(mode="json")
    packet["appraisal"]["certainty"] = "3"
    packet["appraisal"]["agency"] = 1.0
    packet["feeling"]["anxiety"] = -1.0
    raw["appraisal"][0] = 5.0
    assert episodes.decode(json.dumps(raw), {}) == original
    assert episodes.decode(json.dumps(packet), {}) == original


def test_same_name_clarification_cannot_point_or_move():
    with app() as (client, model):
        ask(client, model, "同事小冬喜歡咖啡，表妹小冬喜歡奶茶。", who="other",
            facts=[("同事小冬", "喜好", "咖啡", "add", ""), ("表妹小冬", "喜好", "奶茶", "add", "")])
        model.stance = dict(stance="abstention", answerable=False, quote="你說的是哪一位？")
        model.secondary = {"action": True}
        trace, frames, _ = ask(client, model, "小冬喜歡什麼？", who="question", recall=True,
                               action="point_at", target="tea_black", spoken="你說的是哪一位？",
                               refs=[], grounded="unknown", update={"select": ["e0"]})
        assert not trace["error"] and not frames[0]["actions"]


@pytest.mark.parametrize("target,action,outcome", [
    ("tea_black", "none", "external_report"),
    ("lamp_01", "none", "external_report"),
    ("book_01", "none", "external_report"),
    ("book_02", "inspect", "pending"),
    ("", "inspect", "external_report"),
    ("", "none", "unknown"),
])
def test_unobserved_actions_and_ambiguous_intent_cannot_settle_promises(tmp_path, target, action, outcome):
    file = tmp_path / "pending.db"
    with app(file) as (c, m):
        ask(c, m, "下回我會陪你看看。", event="promise", target=target)
        command(c, 1, "end")
    with app(file, day=2) as (c, m):
        trace, _, _ = ask(c, m, "那現在就來吧。", day=2, event="fulfillment", link="e0",
                          action=action, target=target or "book_02", update={"outcome": outcome},
                          verdict="premature")
        assert trace["event_check"] == "awaiting_outcome"
        assert not trace["story_event"]
        assert not any(row["value"] == "fulfillment" for row in memories(c))


def test_external_result_needs_an_explicit_past_report(tmp_path):
    file = tmp_path / "reported.db"
    with app(file) as (c, m):
        ask(c, m, "下次來之前我會替你寄信。", event="promise")
        command(c, 1, "end")
    with app(file, day=2) as (c, m):
        trace, _, _ = ask(c, m, "答應你的信我已經寄了。", day=2, event="fulfillment",
                          link="e0", update={"outcome": "external_report"})
        assert trace["linked_event"] and trace["story_event"] == "fulfillment"


def test_old_report_cannot_close_a_scene_promise_in_journal_or_arc(tmp_path, monkeypatch):
    from yining_agent import agenda, working
    from yining_agent.psychology import service

    file = tmp_path / "legacy.db"
    with app(file) as (c, m):
        ask(c, m, "明天一起讀書吧。", event="promise", target="book_02")
        command(c, 1, "end")
    with app(file, day=2) as (c, m):
        with monkeypatch.context() as old:
            old.setattr(service, "needs_receipt", lambda p: False)
            old.setattr(agenda, "needs_receipt", lambda p: False)
            ask(c, m, "我們剛才看過了。", day=2, event="fulfillment", link="e0",
                update={"outcome": "external_report"})
            assert any(r["value"] == "fulfillment" for r in memories(c))
        assert not any(r["value"] == "fulfillment" for r in memories(c))
        store = MemoryStore(file)
        with store.transaction() as db:
            rows = store.list(db, "case")
            assert any(r.value == "fulfillment" for r in rows)
            assert not any(r.value == "fulfillment" for r in working.relationship_arc(rows, 2, True)[1])
            assert any(r.value == "promise" and v["status"] == "open" for r, v in agenda.events(rows, True))


@pytest.mark.parametrize("execution", ["inspect@book_01", "point_at@tea_black", "unavailable"])
def test_speech_cannot_authorize_its_own_unrequested_action(execution):
    from yining_agent import adjudication

    with app() as (c, m):
        complete = m._complete

        async def audit(job):
            raw = await complete(job)
            if job["messages"][0]["content"].startswith(episodes.BOUNDARY + adjudication.SPEECH):
                return json.dumps({**json.loads(raw), "execution": execution})
            return raw

        m._complete = audit
        trace, frames, _ = ask(c, m, "等一下再看。", spoken="我現在就做。")
        assert trace["error"] == "review_premature" and not frames[-1]["actions"]


@pytest.mark.parametrize("future,reviewed,expected", [
    ("book_02", "", "next_book_02"),
    ("", "tea_black", "next_tea_black"),
    ("comic", "comic", "next_comic"),
    ("lamp_01", "water", "next_unresolved"),
    ("not_in_catalog", "", "next_unresolved"),
    ("", "", "next_unspecified"),
])
def test_future_subject_is_independent_of_present_target(future, reviewed, expected):
    from yining_agent.psychology.service import needs_receipt

    with app() as (c, m):
        m.secondary = dict(promise_target=reviewed)
        trace, frames, _ = ask(c, m, "下次一定一起看。", event="promise", target="book_01",
                               update={"promise_target": future})
        assert not frames[0]["actions"]
        promise = next(MemoryRecord.model_validate(r) for r in memories(c) if r["value"] == "promise")
        assert promise.key == trace["commitment"] == expected
        assert needs_receipt(promise) == (expected != "next_unspecified")
