"""Multi-visit behavior with actual coordinator, SQLite, schema and simulated world receipts."""
import json
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from yining_agent.providers import MockProvider
from fastapi.testclient import TestClient
from pydantic import ValidationError

from yining_agent.api import create_app
from yining_agent.contracts import ROOT
from yining_agent.story import BOOK, DATES, StoryBook, compile_book

BASE = {"profile_id": "fixture", "session_id": "test"}
DATES_API = "/v1/dates"
MEM = "/v1/memories?profile_id=fixture"


def date(c, command=None, day=0, expected=200):
    result = c.post(DATES_API, json=dict(BASE, command=command, day=day)) if command else c.get(
        DATES_API + "?profile_id=fixture")
    assert result.status_code == expected, result.text
    return result.json()


def turn(c, text, day=1, source="text", target="", expected=200):
    req = json.loads((ROOT / "protocols/turn.json").read_bytes())
    req.update(BASE, turn_id=uuid4().hex, request_id=uuid4().hex, date_number=day)
    req.update(input=dict(text=text, source=source))
    if target:
        req["world"].update(pointed_object_id=target, pointed_at=datetime.now(timezone.utc).isoformat())
    res = c.post("/v1/turns", json=req)
    assert res.status_code == expected, res.text
    return res.json()


def listen(c, target="book_01", day=1, confirm=True, player=True):
    p = turn(c, "看看這個", day, "gaze", target)
    action, = p["actions"]
    assert action["type"] == "inspect" and action["target_id"] == target
    delivery = dict(BASE, turn_id=p["turn_id"], action_id=action["action_id"])
    body = dict(delivery, protocol_version="1.0", plan_id=p["plan_id"], status="succeeded",
                duration_ms=1000, world_revision=1, observed_events=[dict(
                    event_id=uuid4().hex, actor="yining", target_id=target, action="inspect",
                    participants=["yining", "player"] if player else ["yining"], active=True)])
    ack = c.post("/v1/actions/results", json=body)
    assert ack.status_code == 200, ack.text
    if confirm:
        for _ in range(2):
            assert c.post(DATES_API + "/heard", json=delivery).json() == {"heard": player}
    return ack.json()["speech_after"]


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "story.db", source="mock_world", provider=MockProvider())) as c:
        assert date(c)["phase"] == "new"
        assert date(c, "start")["day"] == 1
        yield c


def test_restart_repeat_and_deletion(tmp_path):
    path = tmp_path / "restart.db"
    with TestClient(create_app(path, provider=MockProvider())) as c:
        date(c, "start")
        assert BOOK.finals.get("duration","一年") in turn(c, "我们在一起多久了？")["speech_before"]
        assert listen(c) == DATES.objects["book_01"][0]
        assert date(c)["stories"] == 1
        date(c, "end", 1)
    with TestClient(create_app(path, provider=MockProvider())) as c:
        assert date(c)["phase"] == "ended"
        date(c, "next", 1)
        date(c, "next", 1, 409)
        turn(c, "你好", 1, expected=409)
        assert date(c)["day"] == 2
        turn(c, "我没听清，再说一次", 2)
        assert all(m["value"] != "forgot" for m in c.get(MEM).json()["items"])
        for _ in range(2):
            assert "我說過一次" in turn(c, "第一本书是谁送的？", 2)["speech_before"]
        assert "記混" in turn(c, DATES.objects["book_01"][3], 2)["speech_before"]
        assert date(c)["trust"] == .75
        for _ in range(2):
            turn(c, DATES.objects["book_01"][2], 2)
        assert date(c)["trust"] == .805
        events = c.get(MEM).json()["items"]
        assert sum(m["value"] == "forgot" for m in events) == 1
        ep = next(m for m in events if m["kind"] == "episode")
        assert c.delete("/v1/memories/" + ep["id"] + "?profile_id=fixture").is_success
        assert date(c)["trust"] == .75 and date(c)["stories"] == 0
        assert not any(m["value"] in ("forgot", "mistake", "recall") for m in c.get(MEM).json()["items"])
        date(c, "end", 2)
        assert date(c, "next", 2)["day"] == 3


@pytest.mark.parametrize("target", list(DATES.objects))
def test_revisit_and_memory_control(client, target):
    c = client
    assert listen(c, target, player=False) not in DATES.objects[target]
    assert date(c)["stories"] == 0
    listen(c, target, confirm=False)
    assert date(c)["stories"] == 0
    turn(c, DATES.objects[target][3])
    assert not any(m["value"] == "mistake" for m in c.get(MEM).json()["items"])
    assert listen(c, target) == DATES.objects[target][0]
    assert listen(c, target) == DATES.objects[target][1]
    assert date(c)["stories"] == 1
    assert c.post("/v1/memories/clear", json={"profile_id":"fixture","confirm":True}).is_success
    assert date(c)["stories"] == 0
    assert c.post("/v1/profiles/reset", json={"profile_id":"fixture","confirm":True}).is_success
    assert date(c)["day"] == 0


def test_concern_is_not_betrayal(client):
    for example in ("我和朋友出去", "你出轨了吗", "如果我喜欢别人呢", "朋友说我出轨了", "我没有出轨"):
        turn(client, example)
    assert not client.get(MEM).json()["items"]
    turn(client, "我好像喜欢上别人了")
    view = date(client)
    assert view["trust"] == .75 and view["concern"] > .1
    assert date(client,"end",1)["ending"] == DATES.endings["uneasy"].split("｜")[0]
    recovered = date(client, "next", 1)
    assert recovered["mood"] > view["mood"] and recovered["trust"] == .75
    turn(client, "我没有喜欢别人", 2)
    assert date(client, "end", 2)["ending"] == DATES.endings["repair"].split("｜")[0]


def test_edge_and_ending(client):
    c = client
    turn(c, "我出轨了")
    first = date(c, "end", 1)
    assert first["ending"] == DATES.endings["edge"].split("｜")[0]
    second = date(c, "next", 1)
    assert second["line"] == DATES.fragile
    assert second["trust"] == first["trust"] and second["mood"] < first["mood"]
    turn(c, "我出軌了", 2)
    final = date(c, "end", 2)
    assert final["phase"] == "finished"
    date(c, "next", 2, 409)
    turn(c, "你好", 2, expected=409)


def test_warm_and_quiet(client):
    assert date(client, "end", 1)["ending"] == DATES.endings["quiet"].split("｜")[0]
    date(client,"next",1)
    listen(client,day=2)
    turn(client, DATES.objects["book_01"][2], 2)
    assert date(client, "end", 2)["ending"] == DATES.endings["warm"].split("｜")[0]


def test_pending_book_and_curious_followup(client):
    turn(client, "我们约好下次一起看书")
    date(client, "end", 1)
    start = date(client, "next", 1)
    if "return" not in BOOK.finals:
        assert "一起看書" in start["line"]
    assert not any(m["kind"] == "episode" for m in client.get(MEM).json()["items"])
    listen(client, day=2)
    assert turn(client, "后来呢？", day=2)["speech_before"] == DATES.objects["book_01"][1]
    assert not any(m["value"] == "forgot" for m in client.get(MEM).json()["items"])
    assert date(client)["trust"] > .75


def test_followup_tracks_latest_confirmed_playback(client):
    listen(client, "book_01")
    listen(client, "book_02")
    listen(client, "book_01")
    listen(client, "book_02", confirm=False)
    assert turn(client, "後來呢？")["speech_before"] == DATES.objects["book_01"][1]
    assert DATES.objects["book_01"][0] in turn(client, "再講一次")["speech_before"]
    assert date(client)["stories"] == 2
    events = client.get(MEM).json()["items"]
    assert len([m for m in events if m["key"] == "heard"]) == 3
    assert not any(m["value"] == "forgot" for m in events)


def test_illegal_cross_day_transition_and_unheard(client):
    p = turn(client, "看看那個", source="point", target="book_01")
    date(client, "end", 1, 409)
    client.post("/v1/turns/" + p["turn_id"] + "/cancel", json=BASE).raise_for_status()
    assert client.post("/v1/dates/heard", json=dict(BASE, turn_id=p["turn_id"],
                       action_id=p["actions"][0]["action_id"])).status_code == 409
    assert date(client)["stories"] == 0
    assert client.get("/v1/dates?profile_id=another").json()["phase"] == "new"


def test_private_and_invalid_fields_are_rejected():
    for bad in ({"secret":"private"}, {"age":"17"}, {"duration":"三天"}, {"firstLine":"a"*65},
                {"prop_book_01":"缺了三行"}, {"ending_edge":"没有分隔符"}, {"free_123":"no"}):
        with pytest.raises(ValidationError):
            StoryBook(format="yining.canon.v1", revision=1, finals=bad)
    book = StoryBook(format="yining.canon.v1", revision=1,
                     finals={"home":"台南", "canon":"虛構前史", "firstLine":"嗨！", "day":"設計師"})
    hero, scene, dates = compile_book(book)
    assert hero.identity.hometown == "台南" and hero.identity.occupation == "設計師"
    assert scene.canonical_backstory == ["虛構前史"] and dates.firstLine == "嗨！"


@pytest.mark.parametrize("mask", [0, 4, 5, 7])
def test_first_visit_farewell_requires_dwell_on_all_three_pages(mask):
    with TestClient(create_app(":memory:", source="mock_world", provider=MockProvider())) as c:
        assert date(c, "start")["window_arrival"]
        response = c.post(DATES_API, json=dict(BASE, command="end", day=1, read_pages=mask))
        assert response.status_code == 200
        expected = BOOK.staging.goodbye_read if mask == 7 else BOOK.staging.goodbye_unread
        assert response.json()["line"] == date(c)["line"] == expected
        seen = [m for m in c.get(MEM).json()["items"] if m["key"] == "read_pages"]
        assert len(seen) == int(mask == 7)
        assert not date(c, "next", 1)["window_arrival"]
