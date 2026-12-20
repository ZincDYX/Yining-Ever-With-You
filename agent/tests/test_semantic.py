"""Controlled model outputs exercise the real HTTP adapter, memory and interpreter."""
import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from yining_agent.api import create_app
from yining_agent.contracts import ROOT
from yining_agent.providers import ChatProvider, chat_messages, endpoint
from yining_agent.semantic import AttributionEdit, Interpretation, Reaction, Verdict


def frame(text="", **changes):
    return dict(dict(speaker="self", event="none", confidence=.98, quote=text, operation="none",
                     preference="", note="none", search="", historical=False, target="", action="none"), **changes)


def answer(text="嗯，我想多聽你說一點。", **changes):
    return dict(dict(accept=True, speech=text, refs=[]), **changes)


def body(text, **changes):
    data = json.loads((ROOT / "protocols/turn.json").read_bytes())
    data.update(turn_id=uuid4().hex, request_id=uuid4().hex)
    data["input"]["text"] = text
    data.update(changes)
    return data


@pytest.fixture
def machine(tmp_path, monkeypatch):
    calls, outputs = [], []

    async def send(self, url, **kwargs):
        assert url == "https://model.invalid/v1/chat/completions"
        assert kwargs["headers"]["Authorization"] == "Bearer fictional"
        data = kwargs["json"]
        assert data["response_format"]["json_schema"]["strict"] is True
        assert "fictional" not in json.dumps(data)
        context = json.loads(data["messages"][-1]["content"])
        assert "profile_id" not in context and "session_id" not in context
        if data["response_format"]["json_schema"]["name"] == "Verdict":
            verdict = outputs.pop(0) if outputs and isinstance(outputs[0], str) else "ok"
            return httpx.Response(200, request=httpx.Request("POST", url),
                                  json={"choices": [{"message": {"content": json.dumps({"verdict": verdict})}}]})
        calls.append(context)
        item = outputs.pop(0)
        if isinstance(item, Exception):
            raise item
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"choices": [{"message": {"content": json.dumps(item)}}]})

    monkeypatch.setattr(httpx.AsyncClient, "post", send)
    provider = ChatProvider("https://model.invalid/v1", "demo", "fictional", output="json_schema", notes=True)
    with TestClient(create_app(tmp_path / "save.db", provider=provider)) as c:
        def play(text, analysis, response=None, verdict=None, **changes):
            outputs.extend([analysis, answer() if response is None else response])
            if verdict:
                outputs.append(verdict)
            req = body(text, **changes)
            r = c.post("/v1/turns", json=req)
            assert r.status_code == 200, r.text
            assert c.post("/v1/turns", json=req).json() == r.json()
            return r.json()
        yield c, play, calls


MEM = "/v1/memories?profile_id=fixture"
STATE = "/v1/state?profile_id=fixture"


def test_bedroom_is_background_not_an_action_or_a_shared_event(machine):
    client, play, calls = machine
    result = play("床上是猫吗？", frame(), answer("那是我的貓抱枕，黑白那隻。"))
    assert result["provider"] == "chat:demo" and not result["actions"]
    for request in calls:
        scene = request["scene"]
        assert "貓抱枕" in scene["layout"]
        assert all("抱枕" not in obj["name"] for obj in scene["objects"])
    assert not client.get(MEM).json()["items"]


def test_even_rule_hits_use_model_and_recall_across_sessions(machine):
    c, play, calls = machine
    text = "我出轨了"
    p = play(text, frame(text, speaker="other"), answer("你是在引用那段台詞嗎？"))
    assert p["provider"] == "chat:demo" and not c.get(MEM).json()["items"]
    text = "外面再热，我一到咖啡馆总是点红茶，不加糖"
    p = play(text, frame(text, operation="add", preference="紅茶"))
    assert calls[-1]["proposed"]["operation"] == "ADD"
    assert calls[-1]["recent"][0]["player"] == "我出轨了"
    stored = c.get(MEM).json()["items"][0]
    assert stored["value"] == "紅茶"
    p = play("照旧给我来一杯吧", frame(search="飲品"), answer("你上次說喜歡紅茶呀。", refs=["m0"]),
             session_id="next")
    assert p["memory_refs"] == [stored["id"]] and not calls[-1]["recent"]
    assert len(calls) == 6
    assert set(calls[-1]["after"]) == {"traits", "relationship", "affect"}
    assert "紅茶" in calls[-1]["evidence"][0]["content"]


@pytest.mark.parametrize("text", ["我朋友说我出轨了", "假如我背叛了你呢？", "我没有跟别人交往", "如果我真的变心"])
def test_relationship_evidence_guard(machine, text):
    c, play, calls = machine
    play(text, frame(text, event="betrayal"))
    assert c.get(STATE).json()["relationship"]["trust"] == .75
    assert not c.get(MEM).json()["items"]


@pytest.mark.parametrize("kind,tone,strategy", [
    ("attraction", "clinging", "hold_smile"), ("betrayal", "still", "fixation"),
    ("care", "fond", "keepsake"),
])
def test_model_drives_performance_and_delivery_is_per_turn(machine, kind, tone, strategy):
    c, play, calls = machine
    # Same surface form, different controlled interpretations. No keyword triggers.
    text = "我想說的是那件事"
    result = play(text, frame(text, event=kind))
    assert calls[-1]["strategy"] == strategy and calls[-1]["performance"]
    assert result["speech_style"]["tone"] == tone
    assert result["gesture"] == ("none" if kind == "betrayal" else "headtilt")
    assert result["speech_before"] == answer()["speech"]
    assert result["gaze"]["kind"] == "player" and not result["actions"]
    if kind == "attraction":
        assert c.get(STATE).json()["relationship"]["trust"] == .75
        assert c.get(MEM).json()["items"][0]["status"] == "unconfirmed"
    other = play("今天我跟同學去趕報告", frame())
    assert "performance" not in calls[-1]
    assert other["speech_style"]["tone"] not in ("clinging", "still", "fond")


def test_rejected_or_unfounded_event_cannot_direct_the_actor(machine):
    c, play, calls = machine
    text = "我沒有喜歡上別人"
    result = play(text, frame(text, event="denial"))
    assert "performance" not in calls[-1] and result["speech_style"]["tone"] != "relieved"
    text = "我想跟你說件事"
    result = play(text, frame(text, event="betrayal"), answer(accept=False))
    assert result["speech_style"]["tone"] != "still" and not c.get(MEM).json()["items"]
    quote = "如果我對別人動心呢？"
    result = play(quote, frame(quote, event="attraction"))
    assert "performance" not in calls[-1] and result["speech_style"]["tone"] != "clinging"


def test_affair_apology_differs_from_retraction_or_a_broken_promise(machine):
    c, play, calls = machine
    for issue in ("breach", "betrayal"):
        text = "我確實做了這件事"
        initial = play(text, frame(text, event=issue))
        assert (initial["speech_style"]["tone"] == "still") == (issue == "betrayal")
        text = "我很抱歉，我願意改"
        play(text, frame(text, event="apology"))
        assert (calls[-1]["strategy"] == "guarded_repair") == (issue == "betrayal")


@pytest.mark.parametrize("second", ["ok", "unsupported"])
def test_local_spoken_redraft_requires_independent_review(machine, monkeypatch, second):
    client, play, _ = machine
    audits, edits = [], []

    async def check(self, audit):
        audits.append(dict(audit))
        return Verdict(verdict="unsupported" if len(audits) == 1 else second)

    async def rewrite(self, player, mood, reason):
        edits.append((player, reason))
        return AttributionEdit(speech="好啦，我就喜歡聽你這樣說。")

    monkeypatch.setattr(ChatProvider, "verify", check)
    monkeypatch.setattr(ChatProvider, "rewrite_spoken_line", rewrite, raising=False)
    text = "我擔心你熬夜"
    result = play(text, frame(text, event="care"), answer("昨晚你送了蛋糕給我。"))
    assert edits == [(text, "unsupported")] and len(audits) == 2
    assert audits[0] | {"speech": audits[1]["speech"]} == audits[1]
    if second == "ok":
        assert result["speech_before"] == "好啦，我就喜歡聽你這樣說。"
        assert result["speech_style"]["tone"] == "fond"
        assert [m["value"] for m in client.get(MEM).json()["items"]] == ["care"]
    else:
        assert result["provider"] == "fallback:review_unsupported"
        assert not client.get(MEM).json()["items"]


@pytest.mark.parametrize("first,edits,verdict", [
    ("你好。", ["嗨，過來坐。"], "chat:demo"),
    ("你好。", ["你好？"], "fallback:echoed_input"),
    ("你又去花園了。", ["你好。", "今天怎麼這麼早？"], "chat:demo"),
    ("你又去花園了。", ["你好。", "你好！"], "fallback:echoed_input"),
])
def test_plain_chat_echo_has_a_bounded_repair(machine, monkeypatch, first, edits, verdict):
    client, play, _ = machine
    audits, reasons = [], []

    async def check(self, audit):
        audits.append(audit["speech"])
        return Verdict(verdict="unsupported" if audit["speech"] == "你又去花園了。" else "ok")

    async def rewrite(self, player, mood, reason):
        reasons.append(reason)
        return AttributionEdit(speech=edits[len(reasons) - 1])

    monkeypatch.setattr(ChatProvider, "verify", check)
    monkeypatch.setattr(ChatProvider, "rewrite_spoken_line", rewrite, raising=False)
    result = play("你好", frame(), answer(first))
    assert result["provider"] == verdict
    assert len(reasons) == len(edits) and reasons[-1] == "echoed_input"
    if verdict == "chat:demo":
        assert result["speech_before"] == audits[-1] == edits[-1]
    assert not result["actions"] and not client.get(MEM).json()["items"]


def test_echo_edit_cannot_authorize_an_action(machine, monkeypatch):
    _, play, _ = machine

    async def forbidden(*args):
        pytest.fail("action proposals cannot be repaired by a speech edit")

    monkeypatch.setattr(ChatProvider, "rewrite_spoken_line", forbidden, raising=False)
    text = "開燈"
    result = play(text, frame(text, action="lamp_on", target="lamp_01"), answer(text))
    assert result["provider"] == "fallback:echoed_input"
    assert not result["actions"]


def test_spoken_redraft_cannot_salvage_failed_preference(machine, monkeypatch):
    client, play, _ = machine

    async def forbidden(*args):
        pytest.fail("preference writes cannot be rescued by a dialogue edit")

    monkeypatch.setattr(ChatProvider, "rewrite_spoken_line", forbidden, raising=False)
    text = "我喜歡紅茶"
    result = play(text, frame(text, preference="紅茶", operation="add"), verdict="misattributed")
    assert result["provider"] == "fallback:review_misattributed"
    assert not client.get(MEM).json()["items"]


def test_preview_commit_and_retraction(machine):
    c, play, calls = machine
    text = "有件事得坦白，我背着你和同事谈了两个月恋爱"
    play(text, frame(text, event="betrayal"))
    reaction = calls[-1]
    assert reaction["before"]["relationship"]["trust"] == .75
    assert reaction["after"]["relationship"]["trust"] == pytest.approx(.44)
    assert c.get(STATE).json()["relationship"]["trust"] == pytest.approx(.44)
    correction = "刚才我只是在念剧本，那段话不是我的经历"
    repair = play(correction, frame(correction, event="denial"))
    assert repair["speech_style"]["tone"] == "relieved"
    assert c.get(STATE).json()["relationship"]["trust"] == .75
    assert not calls[-1]["recent"]
    assert not any(m["value"] == "betrayal" for m in c.get(MEM).json()["items"])


@pytest.mark.parametrize("bad", [answer(refs=["invented"]), answer(accept=False),
                                  answer(trust=.9), httpx.ReadTimeout("timeout"), {"wrong":"wrong"}])
def test_failed_or_vetoed_second_pass_never_writes(machine, bad):
    c, play, calls = machine
    text = "你冷不冷，我去给你拿条毛毯"
    p = play(text, frame(text, event="care"), bad)
    assert calls[-1]["after"]["affect"]["joy"] > calls[-1]["before"]["affect"]["joy"]
    assert not c.get(MEM).json()["items"] and not p["actions"]
    assert p["provider"].startswith("fallback:") or bad == answer(accept=False)


def test_freeform_note_and_memory_erasure(machine):
    c, play, calls = machine
    text = "我养了只叫豆包的猫"
    play(text, frame(text, note="pet", operation="add"))
    note, = c.get(MEM).json()["items"]
    assert note["kind"] == "note" and note["value"] == text
    play("那只毛孩子叫什么", frame(search="寵物 貓"), answer("叫豆包呀。", refs=["m0"]))
    assert "豆包" in calls[-1]["evidence"][0]["content"]
    assert c.delete("/v1/memories/" + note["id"] + "?profile_id=fixture").is_success
    play("有只什么动物", frame())
    assert not calls[-1]["recent"] and not calls[-1]["evidence"]
    play("我家有只猫", frame("我家养了三只猫", note="pet", operation="add"))
    play("我电话是123456789", frame("我电话是123456789", note="pet", operation="add"))
    assert not c.get(MEM).json()["items"]


def test_previous_notes_are_not_sent_when_disabled(machine):
    c, play, calls = machine
    text = "我养了只叫豆包的猫"
    play(text, frame(text, note="pet", operation="add"))
    c.app.state.core.provider.notes = False
    play("宠物呢", frame(search="猫"), session_id="fresh")
    assert not calls[-1]["evidence"] and not calls[-1]["recent"]
    assert len(c.get(MEM).json()["items"]) == 1


def test_semantic_note_lookup_beats_unrelated_preferences(machine):
    c, play, calls = machine
    text = "我领养的边牧叫芝麻"
    play(text, frame(text, note="pet", operation="add"))
    for value in ("紅茶", "咖啡", "烏龍茶", "水", "綠茶", "奶茶"):
        text = "我也喜欢" + value
        play(text, frame(text, preference=value, operation="merge"))
    play("那个毛孩子叫什么来着", frame(speaker="question", note="pet"),
         answer("是芝麻呀。", refs=["m0"]), session_id="new")
    assert len(calls[-1]["evidence"]) == 6
    assert "芝麻" in calls[-1]["evidence"][0]["content"]


def test_correction_removes_invalid_context_and_avoids_stale_history(machine):
    c, play, calls = machine
    play("我最常点红茶", frame("我最常点红茶", preference="紅茶", operation="add"))
    text = "我刚才讲反了，我一直都选咖啡"
    play(text, frame(text, preference="咖啡", operation="correct"))
    assert not calls[-1]["recent"] and calls[-1]["proposed"]["operation"] == "CORRECT"
    play("之前我选哪杯", frame(search="飲品", historical=True))
    # The cup still exists in the room. Only its association with the player is invalid.
    assert any(o["name"] == "紅茶" for o in calls[-1]["scene"]["objects"])
    assert not calls[-1]["recent"]
    assert [m["content"] for m in calls[-1]["evidence"]] == ["玩家自述飲品偏好「咖啡」"]
    assert list(m["value"] for m in c.get(MEM).json()["items"]) == ["咖啡"]


def test_a_story_requires_completed_playback(machine):
    c, play, calls = machine
    base = dict(profile_id="fixture", session_id="session_01")
    c.post("/v1/dates", json=dict(base, command="start", day=0)).raise_for_status()
    text = "送书那位原来是你姐姐呀"
    f = frame(text, event="recall", target="book_01")
    play(text, f, date_number=1)
    assert c.get(STATE).json()["relationship"]["trust"] == .75
    p = play("想听听这本的来历", frame(action="inspect", target="book_01"), date_number=1)
    a, = p["actions"]
    delivery = dict(base, turn_id=p["turn_id"], action_id=a["action_id"])
    c.post("/v1/actions/results", json=dict(delivery, protocol_version="1.0", plan_id=p["plan_id"],
           status="succeeded", world_revision=1, duration_ms=123, observed_events=[dict(event_id=uuid4().hex,
           actor="yining", action="inspect", target_id="book_01", participants=["player","yining"],
           active=True)])).raise_for_status()
    play(text, f, date_number=1)
    assert not calls[-1]["scene"]["told"]
    assert c.post("/v1/dates/heard", json=delivery).json()["heard"]
    play(text, f, date_number=1)
    assert calls[-1]["scene"]["told"]["book_01"]
    assert c.get(STATE).json()["relationship"]["trust"] == pytest.approx(.805)
    play(text, f, date_number=1)
    assert c.get(STATE).json()["relationship"]["trust"] == pytest.approx(.805)


def test_server_controls_side_effects(machine):
    c, play, calls = machine
    for text in ("你觉得灯怎么样", "看看灯", "不要开灯"):
        assert not play(text, frame(action="lamp_on", target="lamp_01"))["actions"]
    assert not play("看看书", frame(action="inspect", target="book_88"))["actions"]
    play("我喜欢红茶", frame("我喜欢红茶", operation="add", preference="烏龍茶"))
    assert not c.get(MEM).json()["items"]


def test_edit_between_phases_prevents_commit(tmp_path):
    async def run():
        entered = asyncio.Event()
        resume = asyncio.Event()

        class Waiting:
            name, semantic, notes, budget = "chat:test", True, False, 3

            async def interpret(self, text, *args):
                return Interpretation(**frame(text, event="care"))

            async def respond(self, data):
                entered.set()
                await resume.wait()
                return Reaction(**answer())

        app = create_app(tmp_path / "isolated.db", provider=Waiting())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as c:
            task = asyncio.create_task(c.post("/v1/turns", json=body("我想把我的围巾借你")))
            await asyncio.wait_for(entered.wait(), 2)
            assert (await c.post("/v1/memories/clear", json=dict(profile_id="fixture",confirm=True))).is_success
            resume.set()
            assert (await task).status_code == 409
            assert not (await c.get(MEM)).json()["items"]
    asyncio.run(run())


@pytest.mark.parametrize("value", ["http://public.invalid", "https://user@localhost", "http://localhost:0",
                                   "https://example.test?key=1", "https://example.test/#x"])
def test_endpoint_validation(value):
    with pytest.raises(ValueError):
        endpoint(value)


def test_endpoint_variants():
    assert endpoint("https://model.invalid/") == "https://model.invalid/v1/chat/completions"
    assert endpoint("http://localhost:11434/v1/chat/completions/") == "http://localhost:11434/v1/chat/completions"
    assert endpoint("https://model.invalid/api/v3") == "https://model.invalid/api/v3/chat/completions"


def test_no_environment_switch_to_rules(monkeypatch):
    from yining_agent.providers import configured_provider
    for key in ("YINING_PROVIDER", "YINING_BASE_URL", "YINING_CHAT_URL", "YINING_MODEL"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValueError):
        configured_provider()
    monkeypatch.setenv("YINING_PROVIDER", "mock")
    monkeypatch.setenv("YINING_BASE_URL", "http://localhost")
    monkeypatch.setenv("YINING_MODEL", "demo")
    with pytest.raises(ValueError):
        configured_provider()


def test_voice_memory_recommendation_and_citation(machine):
    c, play, calls = machine
    text = "我最喜歡喝烏龍茶"
    play(text, frame(text, operation="add", preference="烏龍茶"),
         input=dict(text=text, source="asr", confidence=.96))
    pref, = c.get(MEM).json()["items"]
    q = "按我的口味選一杯，能指給我看嗎"
    p = play(q, frame(q, action="recommend", speaker="question"),
             answer("照你的口味，要不要喝烏龍茶？", refs=["m0"], choice="m0"), session_id="later")
    action, = p["actions"]
    assert action["type"] == "point_at" and action["target_id"] == "tea_oolong"
    assert p["memory_refs"] == [pref["id"]]


def test_negative_preference_and_false_recollections(machine):
    c, play, calls = machine
    t = "我不喜歡紅茶"
    play(t, frame(t, operation="add", preference="紅茶"))
    assert not c.get(MEM).json()["items"]
    p = play("那天呢", frame(), answer("那天在巴黎，你牽著我的手看夜景。"))
    assert p["provider"] == "fallback:unsupported_recollection"
    t = "我很喜歡紅茶"
    play(t, frame(t, operation="add", preference="紅茶"))
    p = play("上次呢", frame(), answer("我記得我們在巴黎一起看了夜景。", refs=["m0"]))
    assert p["provider"] == "fallback:unsupported_recollection"


def test_verifier_veto_is_atomic(machine):
    c, play, calls = machine
    t = "我想一起喝紅茶"
    p = play(t, frame(t, event="care", preference="紅茶", operation="add"), verdict="misattributed")
    assert p["provider"] == "fallback:review_misattributed"
    assert not c.get(MEM).json()["items"] and not p["actions"]
    assert c.get(STATE).json()["relationship"]["trust"] == .75


@pytest.mark.parametrize("source", ["point", "gaze"])
def test_sensor_is_silent_and_never_creates_dialogue(machine, source):
    from datetime import datetime, timezone
    c, play, calls = machine
    c.post("/v1/dates", json=dict(profile_id="fixture", session_id="session_01", command="start", day=0)).raise_for_status()
    world = body("x")["world"]
    world.update(pointed_object_id="book_01", pointed_at=datetime.now(timezone.utc).isoformat())
    req = body("我出軌了", world=world)
    req["input"]["source"] = source
    # A sensor skips interpretation. Even an injected text field must be ignored.
    p = play("我出軌了", answer("想看看這本嗎？"), world=world, input=req["input"], date_number=1)
    assert p["provider"] == "chat:demo" and p["actions"][0]["type"] == "inspect"
    assert len(calls) == 1 and calls[0]["player"] == ""
    assert not c.get(MEM).json()["items"]


def test_gameplay_does_not_call_the_rule_baseline(machine, monkeypatch):
    from yining_agent import coordinator
    from yining_agent.memory import store
    from yining_agent.psychology import service

    def forbidden(*args, **kwargs):
        pytest.fail("real dialogue reached the deterministic benchmark")

    for module, name in ((store.MemoryStore, "explain"), (coordinator, "grounded"), (coordinator, "classify"),
                         (store, "parse_statement"), (service, "classify")):
        monkeypatch.setattr(module, name, forbidden)
    c, play, _ = machine
    text = "我喜歡烏龍茶"
    plan = play(text, frame(text, operation="add", preference="烏龍茶"))
    assert plan["provider"] == "chat:demo"
    assert c.get(MEM).json()["items"][0]["value"] == "烏龍茶"
    denied = play("看看這個", frame(), answer("我剛剛看到窗外有一棵櫻花樹。"), verdict="unsupported")
    assert denied["provider"] == "fallback:review_unsupported"
    assert not denied["actions"]


def test_contrasting_preferences_do_not_veto_an_unrelated_correction(machine):
    c, play, _ = machine
    text = "平常一進店就點烏龍茶"
    play(text, frame(text, operation="add", preference="烏龍茶"))
    assert [m["value"] for m in c.get(MEM).json()["items"]] == ["烏龍茶"]
    text = "我不再喝烏龍茶，現在喜歡紅茶"
    play(text, frame(text, operation="update", preference="紅茶"))
    assert [m["value"] for m in c.get(MEM).json()["items"] if m["status"] == "active"] == ["紅茶"]


@pytest.mark.parametrize(("line", "error"), [
    ("你還記得我最喜歡的書嗎？", "echoed_input"),
    ("我記得，你最喜歡的是漫畫。", "unused_preference"),
    ("我喜歡看小說和漫畫，今天希望你也喜歡。", "wrong_speaker"),
])
def test_ref_id_is_not_an_answer(machine, line, error):
    c, play, _ = machine
    text = "我最喜歡小說"
    play(text, frame(text, operation="add", preference="小說"))
    q = "你還記得我最喜歡的書嗎?"
    plan = play(q, frame(q, speaker="question", search="書"), answer(line, refs=["m0"]), session_id="later")
    assert plan["provider"] == "fallback:" + error
    assert not plan["actions"] and not plan["memory_refs"]
    assert [m["value"] for m in c.get(MEM).json()["items"]] == ["小說"]


def test_local_grammar_has_actor_state_and_separate_partner(monkeypatch):
    provider = ChatProvider("http://127.0.0.1:11439/v1", "fixture", output="json_schema")
    captured = []

    async def generate(schema, prompt, data):
        captured.append(data)
        return Reaction(**answer("你偏愛爵士樂呀。", refs=["m0"]))

    monkeypatch.setattr(provider, "_call", generate)
    state = {"traits": {"warmth": .8}, "relationship": {"trust": .7}, "affect": {"joy": .4}}
    data = dict(scene=dict(source="asr", day=2, objects=[], pointing=None, told={}),
                proposed=dict(action=None), strategy="warm", recent=[], detail="", player="我愛聽什麼",
                before=state, after=state,
                evidence=[dict(ref="m0", player_preference="爵士樂")])
    result = asyncio.run(provider.respond(data))
    actual, = captured
    assert result.refs == ["m0"]
    assert actual["戀人剛說"] == data["player"] and actual["對方喜歡的東西"] == {"m0": "爵士樂"}
    assert actual["狀態"] == state and actual["來源"] == "asr"


def test_local_attribution_revision_is_bounded_and_reviewed(machine):
    c, play, calls = machine
    provider = c.app.state.core.provider
    provider.local_revision = True
    text = "我平常會聽古典樂"
    play(text, frame(text, operation="add", preference="古典樂"))
    seen = []

    async def revise(facts, preference, strategy):
        seen.append(facts)
        return AttributionEdit(speech="你平常聽古典樂呀。")

    provider.reattribute = revise
    question = "我愛聽什麼"
    wrong = answer("我喜歡古典樂。", refs=["m0"])
    p = play(question, frame(question, speaker="question"), wrong)
    assert p["speech_before"] == "你平常聽古典樂呀。" and len(p["memory_refs"]) == 1
    assert len(seen) == 1 and seen[0][0]["player_preference"] == "古典樂"
    p = play(question, frame(question, speaker="question"), wrong, verdict="unsupported")
    assert p["provider"] == "fallback:review_unsupported"
    assert len(seen) == 2 and len(c.get(MEM).json()["items"]) == 1


def test_overnight_recovery_is_not_dialogue_evidence(machine):
    c, play, calls = machine
    session = dict(profile_id="fixture", session_id="session_01")
    c.post("/v1/dates", json=dict(session, command="start", day=0)).raise_for_status()
    t = "我偏愛紅茶"
    play(t, frame(t, operation="add", preference="紅茶"), date_number=1)
    for command in ("end", "next"):
        c.post("/v1/dates", json=dict(session, command=command, day=1)).raise_for_status()
    play("我的口味呢", frame(speaker="question", search="紅茶"), date_number=2)
    assert calls[-1]["scene"]["day"] == 2
    assert [m["kind"] for m in calls[-1]["evidence"]] == ["preference"]
    assert any(m["value"] == "overnight" for m in c.get(MEM).json()["items"])


def test_model_selects_nonfirst_cited_object(machine, monkeypatch):
    c, play, calls = machine
    ranking = []

    async def rerank(self, query, documents):
        ranking.append((query, documents))
        # Always put black tea first. The responder must still get to decide.
        return [.95 if "紅茶" in doc else .8 for doc in documents]

    monkeypatch.setattr(ChatProvider, "rerank", rerank, raising=False)
    for drink in ("烏龍茶", "紅茶"):
        text = "我也喜歡" + drink
        play(text, frame(text, preference=drink, operation="merge"))
    text = "按我平常口味指一杯，今天別選紅茶"
    result = play(text, frame(text, action="recommend", search="平常的選擇"),
                  answer("那就烏龍茶吧。", choice="m1", refs=["m1"]))
    assert "平常的選擇" in ranking[-1][0] and len(ranking[-1][1]) == 2
    assert "fixture" not in str(ranking)
    assert calls[-1]["options"] == [dict(ref="m0", name="紅茶"), dict(ref="m1", name="烏龍茶")]
    assert [a["target_id"] for a in result["actions"]] == ["tea_oolong"]
    assert result["memory_refs"] == [next(m["id"] for m in c.get(MEM).json()["items"] if m["value"] == "烏龍茶")]


@pytest.mark.parametrize("choice,refs,expected", [
    ("m0", [], "fallback:unknown_memory"),
    ("m2", ["m0"], "fallback:unknown_memory"),
    ("", [], "chat:demo"),
])
def test_no_implicit_first_choice(machine, choice, refs, expected):
    _, play, _ = machine
    text = "我喜歡烏龍茶"
    play(text, frame(text, operation="add", preference="烏龍茶"))
    result = play("按我喜好指一杯", frame(action="recommend"), answer(choice=choice, refs=refs))
    assert result["provider"] == expected and not result["actions"]


@pytest.mark.parametrize("scores", [[], [1, 0], [-.1], [1.1], [True], [float("nan")]])
def test_malformed_rankings_never_authorize_writes(machine, monkeypatch, scores):
    c, play, _ = machine
    text = "我喜歡烏龍茶"
    play(text, frame(text, operation="add", preference="烏龍茶"))

    async def rerank(self, query, documents):
        return scores

    monkeypatch.setattr(ChatProvider, "rerank", rerank, raising=False)
    text = "我現在喜歡紅茶"
    result = play(text, frame(text, operation="update", preference="紅茶"))
    assert result["provider"] == "fallback:invalid_ranking"
    assert [m["value"] for m in c.get(MEM).json()["items"]] == ["烏龍茶"]


def test_approach_requires_target_permission_and_visibility():
    from yining_agent.contracts import TurnRequest, Intent
    from yining_agent.planning import allowed, execution_timeout
    from yining_agent.contracts import ACTIONS
    req = TurnRequest.model_validate(body("這個"))
    obj = req.world.objects[0]
    intent = Intent(type="inspect", target_id=obj.id)
    obj.reachable = False
    req.world.capabilities.append("approach_book_01")
    assert not allowed(req, intent)
    req.world.capabilities.append("approach_" + obj.id)
    assert allowed(req, intent)
    assert execution_timeout(req, obj.id) == ACTIONS.approach_timeout_seconds
    assert execution_timeout(req, "water") == ACTIONS.timeout_seconds
    obj.reachable = True
    assert execution_timeout(req, obj.id) == ACTIONS.timeout_seconds
    obj.reachable = False
    obj.visible = False
    assert not allowed(req, intent)
    obj.visible = True
    obj.actions.remove("inspect")
    assert not allowed(req, intent)


def test_authored_history_is_not_a_player_memory(machine, monkeypatch):
    from yining_agent import api, story
    book = story.StoryBook(format="yining.canon.v1", revision=7, finals={"canon": "兩人在書攤相遇。"})
    monkeypatch.setattr(api, "parse_content", lambda _: (book, *story.compile_book(book)))
    c, play, calls = machine
    p = play("我們怎麼認識的？", frame(speaker="question"), answer("我記得我們在書攤相遇。", refs=["c0"]))
    assert calls[-1]["backstory"] == {"c0": "兩人在書攤相遇。"}
    assert p["provider"] == "chat:demo" and not p["memory_refs"]
    assert not c.get(MEM).json()["items"]
    p = play("還有呢？", frame(speaker="question"), answer("在海邊。", refs=["c1"]))
    assert p["provider"] == "fallback:unknown_memory"


@pytest.mark.parametrize("key", ["recent", "近況"])
def test_follow_up_keeps_only_the_last_exchange_in_separate_roles(key):
    old = {"player": "你先猜", "yining": "不猜。"}
    last = {"player": "猜我碰到誰了？", "yining": "誰啊？", "profile_id": "private"}
    data = {key: [old, last], "player": "樓下那隻三花。", "proposed": {}, "evidence": []}
    messages = chat_messages(Reaction, "role", data)
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert json.loads(messages[1]["content"]) == {"上輪": last["player"]}
    assert json.loads(messages[2]["content"]) == {"speech": last["yining"]}
    assert json.loads(messages[3]["content"]) == {**data, key: []}
    assert data[key] == [old, last]
    fresh = chat_messages(Reaction, "role", {**data, key: []})
    assert fresh == [{"role": "system", "content": "role"}, messages[-1]]


@pytest.mark.parametrize("schema,extra", [
    (Interpretation, {}), (Verdict, {}), (Reaction, {"evidence": [{"ref": "m1"}]}),
    (Reaction, {"proposed": {"action": "inspect"}}), (Reaction, {"proposed": {"event": "denial"}}),
])
def test_history_roles_do_not_leak_into_fact_or_action_checks(schema, extra):
    data = dict(recent=[{"player": "你猜", "yining": "貓？"}], **extra)
    messages = chat_messages(schema, "role", data)
    assert [m["role"] for m in messages] == ["system", "user"]
    assert json.loads(messages[-1]["content"]) == data


@pytest.mark.parametrize("session,immediate", [("session_01", True), ("another", False)])
def test_retraction_can_date_verified_evidence_without_replaying_the_accusation(machine, session, immediate):
    client, play, calls = machine
    first = "我最近對另一個人動心了。"
    clarification = "剛才是誤會，我沒有喜歡上別人。"
    play(first, frame(first, event="attraction"))
    play(clarification, frame(clarification, event="denial"))
    admission = "我背著你和別人交往了，我承認我出軌了。"
    play(admission, frame(admission, event="betrayal"), session_id=session)
    prompt = calls[-1]
    assert not prompt["recent"]
    assert first not in json.dumps(prompt, ensure_ascii=False)
    assert clarification not in json.dumps(prompt, ensure_ascii=False)
    assert len(prompt["evidence"]) == 1
    marker = prompt["evidence"][0]
    assert marker.get("previous_exchange", False) is immediate
    assert marker.get("relationship_event") == ("denial" if immediate else None)
    assert not any(m["value"] == "attraction" for m in client.get(MEM).json()["items"])
