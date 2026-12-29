"""Offline protocol regressions. Model votes come from test_episodes.Stage."""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

import test_episodes as scene
from test_live import body
from yining_agent.contracts import TurnRequest
from yining_agent.semantic import room_topic
from yining_agent.speech import _perform


def test_stress_is_not_repaired_by_reading_a_journal_or_restarting(tmp_path):
    save = tmp_path / "dates.sqlite"
    with scene.app(save) as (client, stage):
        original = scene.state(client)
        trace, _, _ = scene.ask(client, stage, "我背着你和人交往了。", event="betrayal",
                                update=dict(reliability=0, confidence=.91))
        assert trace["story_event"] == "betrayal"
        assert scene.state(client)["relationship"]["trust"] < original["relationship"]["trust"]
        scene.ask(client, stage, "咱们就到这里吧。", event="breakup")
        prior = scene.state(client)
        assert prior == scene.state(client)
        scene.ask(client, stage, "…", who="sensor", source="ambient", move="wait", spoken="")
        assert scene.state(client)["affect"] == prior["affect"]
        assert scene.state(client)["relationship"] == prior["relationship"]
        scene.command(client, 1, "end")
    with scene.app(save, day=2) as (client, stage):
        restored = scene.state(client)
        for layer in ("traits", "affect", "relationship"):
            assert prior[layer] == restored[layer]
        scene.ask(client, stage, "我昨天跟你說過什麼？", day=2, who="question")
        events = {entry.get("event") for entry in stage.packet["evidence"].values()}
        assert {"betrayal", "breakup"} <= events
        view = client.get("/v1/state/insight", params=dict(profile_id="case")).json()
        assert {t["key"]: t["value"] for t in view["traits"]} == restored["traits"]
        assert not any(ch.isdigit() for ch in view["attitude"])


@pytest.mark.parametrize("who,recipient", [("other", "yining"), ("hypothetical", "yining"),
                                            ("self", "other"), ("self", "unclear")])
def test_one_vote_does_not_establish_a_breakup(who, recipient):
    with scene.app() as (client, stage):
        stage.secondary = dict(recipient=recipient)
        trace, _, _ = scene.ask(client, stage, "要是她提出分開呢？", who=who, event="breakup")
        assert not trace["story_event"]
        assert not any(m["value"] == "breakup" for m in scene.memories(client))


def test_sensor_handoff_and_questions_are_not_execution_receipts(monkeypatch, tmp_path):
    def room():
        req = body()
        req["world"]["objects"].append(dict(id="bass", name="電貝斯", position=[0, 1, 0], actions=[]))
        return req

    monkeypatch.setattr(scene, "body", room)
    path = tmp_path / "room.sqlite"
    with scene.app(path) as (client, stage):
        stage.secondary = dict(room_question="bass")
        scene.ask(client, stage, "这把贝司是什么牌子？", who="other", verdict="unsupported")
        stage.secondary = dict(room_question="bass")
        scene.ask(client, stage, "她昨晚提到了水。", who="other")
        stage.secondary = {}
        scene.ask(client, stage, "紅茶會甜嗎？", who="question")

        def handoff():
            req = room()
            req["world"]["senses"].update(partner_held="tea_black", handed="tea_black")
            return req

        monkeypatch.setattr(scene, "body", handoff)
        scene.ask(client, stage, "…", who="sensor", source="ambient")
        target = stage.actor_input["scene"]["handoff"]
        assert target["giver"] == "玩家" and target["receiver"] == "以寧"
        assert "橙皮" in target["canon"] and "檸檬" not in target["canon"]
        assert not stage.actor_input["scene"]["told"]
        scene.command(client, 1, "end")
    with scene.app(path, day=2) as (client, stage):
        monkeypatch.setattr(scene, "body", room)
        scene.ask(client, stage, "上一次你接到什么？", day=2, who="question")
        rows = stage.packet["evidence"].values()
        assert {(r["player_action"], r["target"]) for r in rows if "player_action" in r} == {
            ("asked_about", "bass"), ("asked_about", "tea_black"), ("handed", "tea_black")}
        order = {r["target"]: r["order"] for r in rows if r.get("player_action") == "asked_about"}
        assert order["bass"] < order["tea_black"]
        assert not any(r.get("shared") or r.get("action") == "inspect" for r in rows)


def test_no_memory_and_invalid_possession():
    with scene.app(mode="NoMemory") as (client, stage):
        scene.ask(client, stage, "要喝烏龍茶嗎？", who="question")
        assert not scene.memories(client)
    req = body()
    for fields in [dict(handed="tea_black"), dict(held="unknown"),
                   dict(held="water", partner_held="water")]:
        with pytest.raises(ValidationError):
            TurnRequest.model_validate({**req, "world": dict(req["world"], senses=fields)})


def test_gaze_requires_fresh_visible_pointer():
    req = body()
    now = datetime.now(timezone.utc)
    req.update(input=dict(text="看看這個", source="gaze"), date_number=1)
    req["world"].update(pointed_at=now, pointed_object_id="tea_black")
    assert room_topic(TurnRequest.model_validate(req), now)[:2] == ("gaze", "tea_black")
    req["world"]["pointed_at"] = None
    assert not room_topic(TurnRequest.model_validate(req), now)


@pytest.mark.parametrize("source", ["asr", "text"])
def test_live_pointer_reveals_the_same_canon_after_release_and_restart(source, monkeypatch, tmp_path):
    def pointed():
        req = body()
        req["world"]["objects"].append(dict(id="shelf_cat", name="紅項圈貓玩偶", position=[0, 1, 0], actions=[]))
        req["world"].update(pointed_at=datetime.now(timezone.utc).isoformat(), pointed_object_id="shelf_cat")
        return req

    path = tmp_path / "pointer.sqlite"
    with scene.app(path) as (client, stage):
        monkeypatch.setattr(scene, "body", pointed)
        scene.ask(client, stage, "這個怎麼在妳這裡？", source=source, who="question")
        assert any(o.get("first_sight") and o["keepsake"] for o in stage.packet["objects"])
        items = [m for m in scene.memories(client) if m["value"] == "shelf_cat"]
        assert [m["key"] for m in items] == ["point"]
        scene.command(client, 1, "end")
    monkeypatch.setattr(scene, "body", body)
    with scene.app(path, day=2) as (client, stage):
        scene.ask(client, stage, "那你為什麼留下來？", day=2, who="question")
        prop = next(o for o in stage.packet["objects"] if o["id"] == "shelf_cat")
        assert not prop["first_sight"] and not prop["visible"] and prop["keepsake"]


@pytest.mark.parametrize("age,visible", [(30, True), (0, False)])
def test_voice_cannot_reveal_hidden_or_expired_target(age, visible):
    from datetime import timedelta
    from yining_agent.semantic import scene as room_view

    now = datetime.now(timezone.utc)
    req = body()
    req.update(input=dict(text="这个呢？", source="asr"), date_number=1)
    req["world"]["objects"].append(dict(id="shelf_cat", name="貓玩偶", position=[0, 1, 0],
                                         visible=visible, actions=[]))
    req["world"].update(pointed_at=now - timedelta(seconds=age), pointed_object_id="shelf_cat")
    request = TurnRequest.model_validate(req)
    assert not room_topic(request, now)
    assert not any(o.get("keepsake") for o in room_view(request, [], now)["objects"])


def test_gesture_and_spoken_question_have_distinct_receipts(monkeypatch):
    def two_cues():
        req = body()
        req["world"].update(pointed_object_id="tea_oolong", pointed_at=datetime.now(timezone.utc).isoformat())
        return req

    with scene.app() as (client, stage):
        monkeypatch.setattr(scene, "body", two_cues)
        scene.ask(client, stage, "那紅茶呢？", source="asr", who="question")
        events = {(m["key"], m["value"]) for m in scene.memories(client) if m["kind"] == "episode"}
        assert ("point", "tea_oolong") in events and ("asked_about", "tea_black") in events


def test_directed_pronunciation_does_not_change_subtitles():
    line = SimpleNamespace(text="有點驚訝。", tone="gentle")
    assert _perform(lambda text, instruction: text, line) == "有點惊亚。"
    assert line.text == "有點驚訝。"


def test_keepsake_requires_seen_object_and_two_unresolved_events(monkeypatch, tmp_path):
    from yining_agent.dates import outcome
    from yining_agent.semantic import scene as room_view

    def bedroom():
        req = body()
        req["world"]["objects"].append(dict(id="shelf_cat", name="紅項圈貓玩偶", position=[0, 1, 0], actions=[]))
        return req

    req = bedroom()
    req["date_number"] = 1
    now = datetime.now(timezone.utc)
    assert not any(o.get("keepsake") for o in room_view(TurnRequest.model_validate(req), [], now)["objects"])

    def pointed():
        req = bedroom()
        req["world"].update(pointed_at=datetime.now(timezone.utc).isoformat(), pointed_object_id="shelf_cat")
        return req

    save = tmp_path / "discovery.sqlite"
    with scene.app(save) as (client, stage):
        monkeypatch.setattr(scene, "body", pointed)
        scene.ask(client, stage, "看看這個", source="point", who="sensor")
        assert any(o.get("first_sight") for o in stage.packet["objects"])
        scene.command(client, 1, "end")
    monkeypatch.setattr(scene, "body", body)
    with scene.app(save, day=2) as (client, stage):
        distress = dict(feeling=[-9, 6, 9, 8, -8, 8, -6, 0])
        report, _, _ = scene.ask(client, stage, "我出轨了。", day=2, event="betrayal", update=distress)
        assert report.get("story_event") == "betrayal"
        found = next(o for o in stage.packet["objects"] if o["id"] == "shelf_cat")
        assert found["visible"] is False and found["keepsake"] and not found["actions"]
        report, _, _ = scene.ask(client, stage, "我想分手。", day=2, event="breakup", update=distress)
        assert report.get("story_event") == "breakup"
        ended = client.post("/v1/dates", json=dict(command="end", profile_id="case", session_id="session", day=2))
        assert ended.json()["cinematic"] and ended.json()["phase"] == "finished"

    def record(kind, value, key="", related=(), status="active"):
        return SimpleNamespace(id=value, value=value, status=status, observation=None,
                               source_kind="attributed_user_statement" if kind == "relationship" else "observation",
                               key=key, kind=kind, related_event_ids=related)

    cat = record("episode", "shelf_cat", "gaze")
    events = [record("relationship", name) for name in ("betrayal", "breakup")]
    state = SimpleNamespace(relationship=dict(trust=.6, emotional_jealousy=.6, cognitive_jealousy=.5),
                            affect=dict(joy=0, calmness=0, anger=1, anxiety=1, sadness=1, negative_affect=1))
    assert outcome(state, events) == "uneasy"
    assert outcome(state, events + [cat]) == "kept"
    assert outcome(state, events[:1] + [cat]) == "uneasy"
    apology = record("relationship", "apology", related=("betrayal",))
    assert outcome(state, [apology, *events, cat]) == "uneasy"
    assert outcome(state, events + [record("episode", "shelf_cat", "gaze", status="superseded")]) == "uneasy"
