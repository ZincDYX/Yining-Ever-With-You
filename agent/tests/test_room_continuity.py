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


def test_directed_pronunciation_does_not_change_subtitles():
    line = SimpleNamespace(text="有點驚訝。", tone="gentle")
    assert _perform(lambda text, instruction: text, line) == "有點惊亚。"
    assert line.text == "有點驚訝。"
