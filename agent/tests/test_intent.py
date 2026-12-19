"""The planner distinguishes observing, recalling and acting on world objects."""

import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from yining_agent.providers import MockProvider
from fastapi.testclient import TestClient

from yining_agent.api import create_app
from yining_agent.contracts import ROOT


@pytest.fixture
def client():
    with TestClient(create_app(":memory:", source="mock_world", provider=MockProvider())) as c:
        yield c


def turn(client, text, *, active=False, pointed="", age=0):
    body = json.loads((ROOT / "protocols/turn.json").read_bytes())
    body["input"]["text"] = text
    body.update(turn_id=uuid4().hex, request_id=uuid4().hex)
    world = body["world"]
    if pointed:
        when = datetime.now(timezone.utc) - timedelta(seconds=age)
        world.update(pointed_object_id=pointed, pointed_at=when.isoformat())
    next(o for o in world["objects"] if o["id"] == "lamp_01")["active"] = active
    result = client.post("/v1/turns", json=body)
    assert result.is_success, result.text
    return result.json()


@pytest.mark.parametrize("text", [
    "不要開燈", "请别关灯", "不要開那個好嗎？", "別看這本書", "我不想看書",
    "我不喜歡烏龍茶", "我不喜歡喝紅茶", "我喜歡喝紅茶嗎？", "我沒說要開燈",
    "這本書你喜歡嗎？", "烏龍茶", "你看過第一本書嗎？", "你看過這本書嗎？",
    "記得上次開那盞燈嗎？",
])
def test_mentions_and_refusals_are_not_requests(client, text):
    plan = turn(client, text, pointed="book_01" if "書" in text else "lamp_01")
    assert not plan["actions"] and plan["follow_up_policy"] == "none"
    assert not client.get("/v1/memories?profile_id=fixture").json()["items"]


@pytest.mark.parametrize("text,active,pointed,change", [
    ("開燈了嗎？", False, "", False), ("那盞燈開著嗎", True, "lamp_01", False),
    ("燈不是已經開了嗎？", True, "", False), ("開燈了沒", False, "", False),
    ("開燈", True, "", False), ("把那盞燈關掉", False, "lamp_01", False),
    ("打开那个", True, "lamp_01", False), ("關燈", True, "", True),
    ("幫我把燈打開好嗎？", False, "", True), ("切換燈", True, "", True),
    ("切換燈", False, "", True), ("打开那个", False, "lamp_01", True),
])
def test_explicit_lamp_request_respects_current_state(client, text, active, pointed, change):
    plan = turn(client, text, active=active, pointed=pointed)
    if change:
        assert [(a["type"], a["target_id"]) for a in plan["actions"]] == [("toggle", "lamp_01")]
    else:
        assert not plan["actions"]
        assert ("亮" if active else "關") in plan["speech_before"]


def test_pointed_object_must_match_and_be_recent(client):
    assert not turn(client, "打開那盞燈", pointed="book_02")["actions"]
    assert not turn(client, "看看那本書", pointed="lamp_01")["actions"]
    assert not turn(client, "打開那個", pointed="lamp_01", age=30)["actions"]
    assert turn(client, "那個", pointed="book_02")["actions"][0]["target_id"] == "book_02"


def test_correction_does_not_reconstruct_history(client):
    turn(client, "我喜歡烏龍茶")
    old = client.get("/v1/memories?profile_id=fixture").json()["items"][0]
    assert client.patch(f"/v1/memories/{old['id']}?profile_id=fixture",
                        json={"value": "紅茶"}).is_success
    plan = turn(client, "我以前喜歡喝什麼？")
    assert "不太確定" in plan["speech_before"]
    assert not plan["memory_refs"] and not plan["actions"]
    assert turn(client, "推薦喝什麼？")["actions"][0]["target_id"] == "tea_black"


@pytest.mark.parametrize("mode", ["FullSystem", "StructuredMemory"])
def test_prior_preference_ranks_above_temporary_choice(mode):
    with TestClient(create_app(":memory:", mode=mode, source="mock_world", provider=MockProvider())) as client:
        turn(client, "我喜歡烏龍茶")
        turn(client, "我更喜歡紅茶")
        turn(client, "今天想喝水")
        plan = turn(client, "我之前最喜欢喝什么？")
        assert not plan["actions"] and len(plan["memory_refs"]) == 1
        assert "烏龍茶" in plan["speech_before"]
        assert turn(client, "推薦喝什麼？")["actions"][0]["target_id"] == "water"
