"""Exercise production SSE decoding, commit, continuation, and interruption without paid calls."""
import asyncio
import json
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx
import pytest

from yining_agent import live
from yining_agent.api import create_app
from yining_agent.contracts import ROOT, TurnRequest
from yining_agent.providers import ChatProvider, streamed_text


def body():
    req = json.loads((ROOT / "protocols/turn.json").read_bytes())
    req.update(profile_id="case", session_id="session", turn_id=uuid4().hex, request_id=uuid4().hex)
    req["input"] = dict(source="text", text="說說你喜歡聽什麼。")
    req["world"]["senses"] = dict(room=True, posture="bed", seat="standing", distance=2)
    return req


class Writer(ChatProvider):
    def __init__(self):
        super().__init__("http://127.0.0.1/v1", "test", output="live", notes=True, flow="classic")
        self.choice = ["question", "none", "none", "", "none", "current", "音樂", .96, []]
        self.opening = ["我喜歡電子樂。", [], "fond", "happy", "nod", "player", "stay", True]
        self.tail = "會想跟著打拍子。"
        self.approvals = ["ok", "ok"]
        self.checked = []
        self.calls = 0

    async def events(self, payload):
        self.calls += 1
        fields = dict(zip(live.Utterance.model_fields, self.opening))
        line = self.tail if self.calls > 1 else json.dumps(fields, ensure_ascii=False)
        for start in range(0, len(line), 4):
            yield line[start:start+4]

    async def perform(self, schema, instruction, packet):
        if schema.__name__ != "Reading":
            return await super().perform(schema, instruction, packet)
        speaker, event, action, target, page, period, search, confidence, claims = self.choice
        return schema(speaker=speaker, event=event, action=action, target=target, page_choice=page,
                      historical=period == "former", search=search, confidence=confidence, quote=packet["player"],
                      claims=[dict(index=i, owner=o, preference=p, topic=t, operation=op)
                              for i, o, p, t, op in claims],
                      change="none", subject="", fact="", relevance=.6, valence=.3, certainty=.6,
                      agency=.2, coping=.5, intensity=.2, threat=0, reserve=.2, belief="", goal="", open_question="")

    async def _complete(self, payload):
        self.checked.append(json.loads(payload["messages"][-1]["content"]))
        return self.approvals.pop(0)


HEADERS = {"Accept": "application/x-ndjson"}


def test_only_verified_append_is_committed_and_replayed(tmp_path):
    model = Writer()
    app = create_app(tmp_path / "case.db", provider=model)
    req = body()
    with TestClient(app) as cli:
        response = cli.post("/v1/turns", json=req, headers=HEADERS)
        assert response.headers["content-type"].startswith("application/x-ndjson")
        one, final = map(json.loads, response.text.splitlines())
        assert one["speech_before"] == model.opening[0]
        assert final == dict(one, speech_before=one["speech_before"] + model.tail)
        assert model.checked[-1]["draft"]["speech"] == final["speech_before"]
        assert cli.post("/v1/turns", json=req, headers=HEADERS).json() == final
        assert model.calls == 2
        who = {key: req[key] for key in ("turn_id", "session_id", "profile_id")}
        status = cli.post("/v1/presentation", json=dict(who, characters=len(one["speech_before"]), complete=False))
        assert status.json()["accepted"]
        recorded = app.state.core.dialogue.working.view(TurnRequest(**req))[0]["recent"][-1]
        assert recorded["cut"] and recorded["yining"] == one["speech_before"]


def test_opening_precedes_tail_generation_and_disconnect_keeps_prefix(tmp_path):
    model = Writer()
    app = create_app(tmp_path / "case.db", provider=model)

    async def stream():
        req = TurnRequest(**body())
        one, frames = await live.delivery(app.state.core, req)
        assert json.loads(await anext(frames))["speech_before"] == model.opening[0]
        assert model.calls == 1 and len(model.checked) == 1
        await frames.aclose()
        assert (await app.state.core.turn(req)) == one
        assert model.calls == 1

    asyncio.run(stream())


@pytest.mark.parametrize("error", ["owner", "unsupported", "ooc", "unauthorized", "unexpected"])
def test_rejected_tail_never_leaves_service(tmp_path, error):
    model = Writer()
    model.approvals[1] = error
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        response = cli.post("/v1/turns", json=body(), headers=HEADERS)
        first, last = map(json.loads, response.text.splitlines())
        assert first == last and model.tail not in response.text


def test_json_client_does_not_request_or_receive_a_tail(tmp_path):
    model = Writer()
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        x = cli.post("/v1/turns", json=body()).json()
        assert x["speech_before"] == model.opening[0] and model.calls == 1


def test_joint_write_requires_authority_and_does_not_stream(tmp_path):
    model = Writer()
    model.choice = ["self", "none", "none", "", "none", "current", "飲品", .97,
                    [[0, "我", "綠茶", "飲品", "add"]]]
    model.opening[0] = "原來是綠茶喔。"
    model.approvals = ["unauthorized"]
    req = body()
    req["input"]["text"] = "我最愛喝綠茶。"
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        result = cli.post("/v1/turns", json=req, headers=HEADERS).json()
        assert result["provider"] == "fallback:review_unwanted"
        assert model.checked[0]["changes"]["fact"] == "綠茶"
        assert not cli.get("/v1/memories", params=dict(profile_id="case")).json()["items"]


@pytest.mark.parametrize("end", ["stop", "length", "content_filter", None])
def test_only_public_complete_sse_text_is_accepted(end):
    frames = [{"reasoning_content": "hidden"}, {"content": "妳"}, {"content": "好"}]
    lines = ["data: " + json.dumps({"choices": [dict(delta=delta, finish_reason=end if i == 2 else None)]})
             for i, delta in enumerate(frames)]
    res = httpx.Response(200, text="\n\n".join(lines + ["data: [DONE]"]))

    async def collect():
        return "".join([chunk async for chunk in streamed_text(res)])

    if end == "stop":
        assert asyncio.run(collect()) == "妳好"
    else:
        with pytest.raises(ValueError):
            asyncio.run(collect())


def test_cached_opening_cannot_grow_after_receipt(tmp_path):
    model = Writer()
    app = create_app(tmp_path / "case.db", provider=model)

    async def stream():
        from yining_agent.contracts import Presentation
        req = TurnRequest(**body())
        plan, frames = await live.delivery(app.state.core, req)
        opening = await anext(frames)
        cut = Presentation(profile_id=req.profile_id, turn_id=req.turn_id, session_id=req.session_id,
                           complete=False, characters=0)
        assert app.state.core.dialogue.working.present(cut)
        assert await anext(frames) == opening
        assert (await app.state.core.turn(req)) == plan
        await frames.aclose()

    asyncio.run(stream())


UNCERTAIN = json.dumps(dict(evidence_answers_question=False, expresses_uncertainty=True, adds_claim=False))


@pytest.mark.parametrize("issue", ["unsupported", "missing"])
def test_uncertainty_recheck_for_readonly_answer(tmp_path, issue):
    model = Writer()
    model.opening[0] = "我沒印象耶。"
    model.opening[-1] = False
    model.approvals = [issue, UNCERTAIN]
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        response = cli.post("/v1/turns", json=body())
        assert response.json()["speech_before"] == model.opening[0]
        assert len(model.checked) == 2
        assert "changes" not in model.checked[0]
        assert model.checked[1]["scene"]["comic"]["title"] == "請勿翻頁"
        assert model.checked[1]["recent"] == model.checked[0]["recent"]


def test_disputed_missing_answer_is_rechecked_by_primary_without_relaxing_write_controls(tmp_path):
    model, auxiliary = Writer(), Writer()
    model.reviewer = auxiliary
    model.opening[0] = "我不記得。"
    model.opening[-1] = False
    auxiliary.approvals = ["missing"]
    model.approvals = [UNCERTAIN]
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        assert cli.post("/v1/turns", json=body()).json()["speech_before"] == model.opening[0]
        assert len(auxiliary.checked) == len(model.checked) == 1
        assert model.checked[0]["candidate"] == model.opening[0]


@pytest.mark.parametrize("bad", [
    "我沒印象。",
    '{"evidence_answers_question":false,"expresses_uncertainty":"true","adds_claim":false}',
    json.dumps(dict(evidence_answers_question=True, expresses_uncertainty=True, adds_claim=False)),
    json.dumps(dict(evidence_answers_question=False, expresses_uncertainty=True, adds_claim=True)),
])
def test_echo_or_unjustified_abstention_does_not_clear_veto(bad):
    model = Writer()
    model.approvals = ["missing", bad]
    packet = dict(proposal={}, detail="", evidence=[], recent=[], player="叫什麼？",
                  draft=dict(speech="我不記得。", refs=[]), character=dict(past=""),
                  scene=dict(objects=[], pointing="", senses={}, comic={}, told=[]))
    check = asyncio.run(live.verify(model, packet))
    assert not check.supported and check.issue == "missing"


def test_fact_guard_does_not_allow_an_old_preference_to_hide_behind_a_roommate():
    from types import SimpleNamespace
    from yining_agent.attribution import verify_values
    other = SimpleNamespace(report=SimpleNamespace(preference="咖啡"), kind="note")
    own = SimpleNamespace(report=None, kind="preference", value="奶茶")
    verify_values("你室友喝咖啡，你愛奶茶。", ["m0", "m1"], [other, own])
    with pytest.raises(ValueError, match="ambiguous_attribution"):
        verify_values("奶茶、咖啡。", ["m0", "m1"], [other, own])
    with pytest.raises(ValueError, match="contradicted_preference"):
        verify_values("你室友喝咖啡，你愛綠茶。", ["m0", "m1"], [other, own])


def test_bad_auxiliary_read_falls_back_without_losing_parallel_draft(tmp_path):
    class BadReader:
        async def perform(self, schema, instruction, packet):
            assert schema.__name__ == "Reading"
            raise ValueError("invalid_axes")

    model = Writer()
    model.reader = BadReader()
    req = body()
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        response = cli.post("/v1/turns", json=req)
        assert response.json()["speech_before"] == model.opening[0]
        trace = cli.get("/v1/trace/" + req["turn_id"], params={"profile_id": req["profile_id"]}).json()
        assert trace["reader_retry"] and model.calls == 1


def test_writer_and_reader_run_concurrently_and_share_no_write_authority(tmp_path):
    class Parallel(Writer):
        async def events(self, payload):
            self.started.set()
            await self.reading.wait()
            async for chunk in super().events(payload):
                yield chunk

        async def perform(self, schema, instruction, packet):
            if schema.__name__ == "Reading":
                self.reading.set()
                await self.started.wait()
            return await super().perform(schema, instruction, packet)

    async def run():
        model = Parallel()
        model.started, model.reading = asyncio.Event(), asyncio.Event()
        core = create_app(tmp_path / "test.db", provider=model).state.core
        plan = await asyncio.wait_for(core.turn(TurnRequest(**body())), timeout=4)
        assert plan.provider == "chat:test" and model.calls == 1 and not plan.actions

    asyncio.run(run())


@pytest.mark.parametrize("ref", ["m3", 3, 0, True])
def test_temporal_redraft_uses_only_filtered_evidence_not_room_props(ref):
    from yining_agent.acting import Performance

    class Recorder(Writer):
        async def events(self, payload):
            data = json.loads(payload["messages"][-1]["content"])
            assert "scene" not in data and "recent" not in data and "character" not in data
            assert data["period"] == "former" and list(data["records"]) == ["m3"]
            assert "烏龍" not in str(data)
            yield json.dumps(dict(speech="你以前喝綠茶。", refs=[ref]))

    line = Performance(speech="你喝烏龍。", refs=[], tone="soft", gesture="nod", face="happy",
                       strength=.5, move="speak", gaze="player")
    packet = dict(window="former", character={"likes": "烏龍"}, revision="", player="我以前喝什麼？",
                  recent=[{"player": "我愛烏龍"}], scene={"drink": "烏龍"},
                  evidence=[dict(ref="m3", time="第1次約會", status="superseded", address="你喝綠茶")])
    if ref not in ("m3", 3):
        with pytest.raises(ValueError):
            asyncio.run(live.recollect(Recorder(), live.Draft(line, False, {}), packet))
        return
    answer = asyncio.run(live.recollect(Recorder(), live.Draft(line, False, {}), packet))
    assert answer.speech == "你以前喝綠茶。" and answer.refs == ["m3"] and answer.tone == line.tone


def batch_result(intent, reply, refs=(), period="current"):
    return [json.dumps(intent), "[4,1,8,4,6,2,0,1]", "[1,0,0,0,0,4,0,0]",
            '["","聊一下","","none"]', period,
            json.dumps([reply, list(refs), "soft", "happy", "nod"])]


def test_joint_citations_are_rebound_and_each_turn_is_verified(tmp_path):
    model = Writer()
    packets = []

    async def batch(jobs):
        assert len(jobs) == 6
        assert jobs[4][1].keys() == {"player"}
        packets.append(jobs[5][1])
        if len(packets) == 1:
            return batch_result(["mine", .98, "紅茶", "add"], "紅茶啊，知道了。")
        assert "紅茶" in jobs[5][1]["已知資料"]["e0"][1]
        return batch_result(["ask", "飲品", False], "你喜歡紅茶。", ["e0"])

    model.turn_batch = batch
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        req = body()
        req["input"]["text"] = "我決定了，最喜歡喝紅茶。"
        first = cli.post("/v1/turns", json=req, headers=HEADERS).json()
        assert first["speech_before"] == "紅茶啊，知道了。"
        req = body()
        req["input"]["text"] = "我喜歡喝什麼？"
        result = cli.post("/v1/turns", json=req, headers=HEADERS).json()
        assert result["speech_before"] == "你喜歡紅茶。"
        assert len(result["memory_refs"]) == 1 and model.calls <= 2
        assert len(model.checked) == 2
        assert model.checked[0]["changes"]["fact"] == "紅茶"
        assert model.checked[1]["draft"]["refs"] == ["m0"]


@pytest.mark.parametrize("intent", [["full"], ["mine", .99, "無效", "add"]])
def test_batch_failure_drops_all_auxiliary_authority(tmp_path, intent):
    model = Writer()

    async def batch(jobs):
        return batch_result(intent, "這句不能說。")

    model.turn_batch = batch
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        req = body()
        result = cli.post("/v1/turns", json=req).json()
        assert result["speech_before"] == model.opening[0]
        assert model.calls == 1
        items = cli.get("/v1/memories", params=dict(profile_id="case")).json()["items"]
        assert not any(row["kind"] in ("note", "preference") for row in items)
        assert "changes" not in model.checked[0]


def test_batch_unapproved_statement_is_neither_spoken_nor_written(tmp_path):
    model = Writer()
    model.approvals = ["unauthorized"]

    async def batch(jobs):
        return batch_result(["mine", .97, "古典樂", "update"], "那就改成古典樂。")

    model.turn_batch = batch
    req = body()
    req["input"]["text"] = "我換口味了，喜歡聽古典樂。"
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        result = cli.post("/v1/turns", json=req, headers=HEADERS).json()
        assert result["provider"] == "fallback:review_unwanted"
        assert not cli.get("/v1/memories", params=dict(profile_id="case")).json()["items"]


@pytest.mark.parametrize("intent,reply,refs", [
    ([], "她說她自己喜歡的啦。", []),
    (["ask", "飲料", False], "你愛烏龍茶。", ["e999"]),
    (["note", .99, "杯子", "add"], "好呀，", []),
])
def test_open_ended_missing_and_incomplete_lines_defer_to_primary(tmp_path, intent, reply, refs):
    model = Writer()

    async def batch(jobs):
        return batch_result(intent, reply, refs)

    model.turn_batch = batch
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        result = cli.post("/v1/turns", json=body()).json()
        assert result["speech_before"] == model.opening[0]
        assert model.calls == 1
        assert len(model.checked) == 1


def test_verified_batch_cancels_unneeded_network_stream(tmp_path):
    class Slow(Writer):
        async def events(self, payload):
            self.started.set()
            try:
                await asyncio.Event().wait()
                yield ""
            finally:
                self.closed.set()

    model = Slow()
    model.started = asyncio.Event()
    model.closed = asyncio.Event()

    async def batch(jobs):
        await asyncio.wait_for(model.started.wait(), timeout=2)
        return batch_result(["mine", .97, "咖啡", "add"], "咖啡喔，記住了。")

    model.turn_batch = batch
    req = body()
    req["input"]["text"] = "我最喜歡喝咖啡。"
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        result = cli.post("/v1/turns", json=req).json()
        assert result["speech_before"] == "咖啡喔，記住了。"
        assert model.closed.is_set() and len(model.checked) == 1


def test_batch_omitted_topic_requires_known_value(tmp_path):
    model = Writer()
    model.approvals = ["unauthorized"]

    async def batch(jobs):
        return batch_result(["facts", .98, [0, "我表姊", "漫畫", "add"], [1, "我", "詩集", "add"]],
                            "表姊愛漫畫，你愛詩集。")

    model.turn_batch = batch
    req = body()
    req["input"]["text"] = "我表姊喜歡漫畫，我喜歡詩集。"
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        result = cli.post("/v1/turns", json=req).json()
        assert result["provider"] == "fallback:review_unwanted"
        effects = model.checked[0]["changes"]
        assert effects["fact"] == "詩集"
        assert effects["claims"][0]["owner"] == "我表姊"
        assert not cli.get("/v1/memories", params=dict(profile_id="case")).json()["items"]


def test_name_recovery_is_verified_then_recalled_from_a_reopened_store(tmp_path):
    path = tmp_path / "memory.db"
    model = Writer()
    statement = "我拿舊椅腳做的衣架叫候鳥。"
    opening = "候鳥，聽起來隨時會飛走。"

    async def batch(jobs):
        if len(jobs) == 2:
            assert jobs[0][1] == {"原話": statement}
            assert jobs[1][1]["台詞"] == opening
            return ["yes", "ok"]
        assert len(jobs) == 6
        if jobs[4][1]["player"] == statement:
            return batch_result([], opening, period='["name","衣架","候鳥"]')
        assert "候鳥" in jobs[5][1]["已知資料"]["e0"][1]
        return batch_result([], "叫候鳥。", ["e0"], 'recall')

    model.turn_batch = batch
    req = body()
    req["input"]["text"] = statement
    with TestClient(create_app(path, provider=model)) as cli:
        assert cli.post("/v1/turns", json=req).json()["speech_before"] == opening
        rows = cli.get("/v1/memories", params=dict(profile_id="case")).json()["items"]
        notes = [m for m in rows if m["kind"] == "note"]
        assert [(m["key"], m["value"]) for m in notes] == [("topic_衣架", statement)]
    req = body()
    req["session_id"] = "new"
    req["input"]["text"] = "我的衣架取了什麼名字？"
    with TestClient(create_app(path, provider=model)) as cli:
        result = cli.post("/v1/turns", json=req).json()
        assert result["speech_before"] == "叫候鳥。"
        assert result["memory_refs"] == [notes[0]["id"]]


@pytest.mark.parametrize("word,auth", [
    ("我的畫叫夜曲嗎？", None),
    ("假如我的畫叫夜曲。", None),
    ("她說我的畫叫夜曲。", None),
    ("我的畫叫序曲。", None),
    ("我的畫叫夜曲。", "no"),
    ("我朋友的畫叫夜曲。", "no"),
    ("我的畫並沒有叫夜曲。", "no"),
    ("我的畫叫夜曲。", "maybe"),
])
def test_suggested_name_is_not_authority_to_write(tmp_path, word, auth):
    model = Writer()
    model.opening[-1] = False
    reviewed = []

    async def batch(jobs):
        if len(jobs) == 2:
            reviewed.append(True)
            return [auth, "ok"]
        return batch_result([], "好別緻的名字。", period='["name","畫","夜曲"]')

    model.turn_batch = batch
    req = body()
    req["input"]["text"] = word
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        result = cli.post("/v1/turns", json=req).json()
        if auth is not None:
            assert reviewed and result["provider"].startswith("fallback:")
        items = cli.get("/v1/memories", params=dict(profile_id="case")).json()["items"]
        assert not any(m["kind"] == "note" for m in items)


@pytest.mark.parametrize("issue,flags,accepted", [
    ("unsupported", "[false,true,false]", True),
    ("missing", "[true,true,false]", False),
    ("owner", "[false,true,false]", False),
    ("ooc", "[false,true,false]", False),
    ("unsupported", "[false,true,true]", False),
    ("unsupported", "[false,false,false]", False),
    ("unsupported", "[0,1,0]", False),
    ("unsupported", "我沒印象。", False),
    ("unsupported", "[false,true,false,true]", False),
])
def test_batch_second_opinion_cannot_clear_claim_or_ownership_error(issue, flags, accepted):
    model = Writer()
    model.approvals = ["invalid"]

    async def batch(jobs):
        assert len(jobs) == 2
        assert jobs[1][1]["candidate"] == "我沒印象。"
        assert "changes" not in jobs[0][1]
        return [issue, flags]

    model.turn_batch = batch
    packet = dict(proposal={}, detail="", question="誰？", evidence=[], recent=[], player="誰？",
                  draft=dict(speech="我沒印象。", refs=[]), character=dict(past=[]),
                  scene=dict(objects=[], pointing="", senses={}, comic={}, told=[]))
    review = asyncio.run(live.verify(model, packet))
    assert review.supported is accepted
    if accepted:
        assert not model.checked


def test_fast_batch_can_finish_without_sending_a_primary_request(tmp_path):
    model = Writer()

    async def batch(jobs):
        return batch_result(["mine", .97, "紅茶", "add"], "紅茶啊，知道了。")

    batch.grace_seconds = 1
    model.turn_batch = batch
    req = body()
    req["input"]["text"] = "我最喜歡喝紅茶。"
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        result = cli.post("/v1/turns", json=req).json()
        assert result["speech_before"] == "紅茶啊，知道了。"
        assert model.calls == 0
        assert model.checked[0]["changes"]["fact"] == "紅茶"


def test_old_value_can_be_generated_without_an_active_draft():
    model = Writer()

    async def batch(jobs):
        job, = jobs
        assert list(job[1]["records"]) == ["m4"]
        return ['{"speech":"那時是紅茶。","refs":[4],"tone":"fond","face":"happy","gesture":"nod"}']

    model.turn_batch = batch
    packet = dict(window="former", player="改之前呢？", revision="",
                  evidence=[dict(ref="m4", time="過去", status="superseded", address="你喝紅茶")])
    line = asyncio.run(live.recollect(model, None, packet))
    assert line.refs == ["m4"] and line.tone == "fond" and model.calls == 0


def test_second_reader_can_reject_an_unsupported_claim_despite_first_approval():
    model = Writer()

    async def batch(jobs):
        return ["ok", "[false,false,true]"]

    model.turn_batch = batch
    packet = dict(proposal={}, detail="", purpose="recall", question="哪裡？", evidence=[], recent=[], player="哪裡？",
                  draft=dict(speech="在車站啊。", refs=[]), character=dict(past=[]),
                  scene=dict(objects=[], pointing="", senses={}, comic={}, told=[]))
    review = asyncio.run(live.verify(model, packet))
    assert not review.supported and review.issue == "unsupported"


@pytest.mark.parametrize("kind", ["share", "advice"])
def test_creative_rewrite_discards_speculative_citation_and_still_gets_reviewed(tmp_path, kind):
    model = Writer()

    async def batch(jobs):
        if len(jobs) == 6:
            return batch_result([], "你去過了。", ["e97"], kind)
        job, = jobs
        assert "已知資料" not in job[1]
        return ["我想畫一隻快遲到的貓。"]

    model.turn_batch = batch
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        req = body()
        req["input"]["text"] = "妳想畫什麼？"
        result = cli.post("/v1/turns", json=req).json()
        assert result["speech_before"] == "我想畫一隻快遲到的貓。"
        assert result["memory_refs"] == []
        assert model.checked[0]["draft"]["speech"] == result["speech_before"]


@pytest.mark.parametrize("verb", ["inspect", "toggle", "none"])
def test_nonverbal_batch_receives_no_player_text_and_no_write_access(tmp_path, verb):
    from datetime import datetime, timezone
    model = Writer()
    model.opening[-1] = False
    calls = []

    async def batch(jobs):
        calls.append(jobs)
        assert len(jobs) == 6 and jobs[0][1]["互動"] == "gaze"
        assert "玩家輸入" not in str(jobs)
        assert "inspect" in jobs[0][1]["可用行為"]
        return [verb, "[4,1,8,4,6,2,0,1]", "[1,0,0,0,0,4,0,0]",
                '["","看看書",""]', '["soft","happy","nod"]', "要一起看看嗎？"]

    model.turn_batch = batch
    req = body()
    req["input"] = dict(source="gaze", text="玩家輸入")
    req["world"].update(pointed_object_id="book_01", pointed_at=datetime.now(timezone.utc).isoformat())
    with TestClient(create_app(tmp_path / "case.db", provider=model, source="mock_world")) as cli:
        req["date_number"] = 1
        start = dict(profile_id=req["profile_id"], session_id=req["session_id"], day=0, command="start")
        assert cli.post("/v1/dates", json=start).is_success
        response = cli.post("/v1/turns", json=req)
        plan = response.json()
        assert calls, plan
        if verb == "inspect":
            assert plan["speech_before"] == "要一起看看嗎？"
            assert model.checked[0]["changes"]["action"]["target_id"] == "book_01"
            assert [(a["type"], a["target_id"]) for a in plan["actions"]] == [("inspect", "book_01")]
        else:
            assert not plan["actions"]
        rows = cli.get("/v1/memories", params=dict(profile_id="case")).json()["items"]
        assert not any(m["kind"] in ("episode", "preference", "note") for m in rows)


@pytest.mark.parametrize("rows,paired", [
    ([[0, "我阿姨", "詩集"], [1, "我", "小說"]], True),
    ([[0, "我阿姨", "散文"], [1, "我", "小說"]], False),
    ([[0, "我同事", "詩集"], [1, "我", "小說"]], False),
    ([[0, "我阿姨", "詩集"], [1, "我", "漫畫"]], False),
    ([[0, "我阿姨", "詩集"], [9, "我", "小說"]], False),
    ([[0, "我阿姨", "詩集"]], False),
])
def test_missing_owner_requires_a_second_grounded_extraction(tmp_path, rows, paired):
    model = Writer()
    req = body()
    req["input"]["text"] = "我阿姨喜歡詩集，我喜歡小說，真的很愛。"

    async def batch(jobs):
        if len(jobs) == 6:
            return batch_result(["mine", .97, "小說", "add"], "改天一起去書店吧。")
        assert len(jobs) == 1
        assert jobs[0][1]["分句"][0] == "我阿姨喜歡詩集"
        return [json.dumps(rows)]

    model.turn_batch = batch
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        assert cli.post("/v1/turns", json=req).json()["provider"].startswith("chat:")
        checks = model.checked[0]["changes"]
        assert checks["fact"] == "小說"
        assert bool(checks.get("claims")) is paired
        items = cli.get("/v1/memories", params=dict(profile_id="case")).json()["items"]
        assert [m["value"] for m in items if m["kind"] == "preference"] == ["小說"]
        assert any(m["value"] == "我阿姨喜歡詩集" for m in items if m["kind"] == "note") is paired


def test_two_complete_creative_sentences_are_checked_together(tmp_path):
    model = Writer()
    sentences = ["我想聽老鐘的聲音。", "有它在就不怕睡過頭了。"]

    reviewed = []

    async def batch(jobs):
        if len(jobs) == 2:
            reviewed.extend([jobs[0][1]["角色回答"], jobs[1][1]["待核台詞"]])
            return ["ok", "clear"]
        if len(jobs) == 6:
            return batch_result([], "這句不要用。", period="share")
        return ["\r\n".join(sentences)]

    model.turn_batch = batch
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        req = body()
        result = cli.post("/v1/turns", json=req, headers=HEADERS).json()
        assert result["speech_before"] == "".join(sentences)
        assert reviewed == ["".join(sentences)] * 2


@pytest.mark.parametrize("text", ["只有半句，\n接下去。", "好。\n角色：新身分。", "好。\n再來。\n第三句。"])
def test_incomplete_or_labeled_lines_cannot_be_spliced(text):
    from types import SimpleNamespace
    from yining_agent.joint import candidate
    reading = SimpleNamespace(speaker="question", event="none", action="none", page_choice="none")
    assert candidate(batch_result([], text)[-1], {}, reading, [], "share") is None


@pytest.mark.parametrize("second_pass", [True, False])
def test_creative_retry_never_exposes_an_unverified_event(tmp_path, second_pass):
    model = Writer()
    model.opening[-1] = False
    # The full actor uses a Performance JSON response, not an SSE Utterance.
    model.approvals = [json.dumps(dict(speech="我想展自己的畫。", refs=[], movement="stay",
                                       tone="fond", face="happy", gesture="nod", gaze="player",
                                       move="speak", strength=.65))]
    reviews, writes = [], []
    new = "我會辦個貓展，因為很有趣。"

    async def batch(jobs):
        if len(jobs) == 6:
            return batch_result([], "待核。", period="share")
        if len(jobs) == 2 and "candidate" in jobs[1][1]:
            assert jobs[1][1]["candidate"] == "我想展自己的畫。"
            return ["ok", "[false,false,false]"]
        if len(jobs) == 2:
            reviews.append(jobs[1][1]["待核台詞"])
            return ["ok", "clear" if len(reviews) == 2 and second_pass else "past"]
        writes.append(jobs[0][1])
        return ["我昨天去了海邊。\n因為我想看海。" if len(writes) == 1 else new]

    batch.grace_seconds = 1
    model.turn_batch = batch
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        req = body()
        req["input"]["text"] = "妳最想辦什麼展覽？"
        response = cli.post("/v1/turns", json=req, headers=HEADERS).json()
        assert reviews == ["我昨天去了海邊。因為我想看海。", new]
        assert "海邊" not in str(writes[1])
        assert response["speech_before"] == (new if second_pass else "我想展自己的畫。")
        assert len(model.checked) == (0 if second_pass else 1)
        assert not response["actions"] and not response["memory_refs"]



def test_reopened_client_rewrites_recycled_line_before_review(tmp_path):
    from yining_agent.working import _compact, repeated
    path = tmp_path / "case.db"
    old, new = "好，那我就坐在你旁邊。", "嗯，這邊留給你。"
    assert repeated("好，那我就坐在你旁邊！", ["好那我就坐在你旁邊"])
    assert not repeated("嗯", ["嗯"])
    assert repeated("好呀，那我們去陽台吹風。", [_compact("好，那我們去陽台吹風。")])
    for i in range(2):
        model = Writer()
        calls = []

        async def batch(jobs):
            if len(jobs) == 2:
                assert jobs[0][1]["避免重複"] == [old]
                assert old not in str(jobs[1])
                calls.append("rewrite")
                return [old, new]
            assert jobs[5][1].get("用過的台詞", []) == ([old] if i else [])
            assert not jobs[5][1]["已知資料"]
            return batch_result(["chat"], old, period="chat")

        batch.grace_seconds = 1
        model.turn_batch = batch
        req = body()
        req["input"]["text"] = "我們靜一下吧。"
        req["session_id"] = f"session{i}"
        with TestClient(create_app(path, provider=model)) as cli:
            result = cli.post("/v1/turns", json=req).json()
            assert result["speech_before"] == (new if i else old)
            assert model.checked[-1]["draft"]["speech"] == result["speech_before"]
            assert calls == (["rewrite"] if i else [])
            receipt = {k: req[k] for k in ("profile_id", "session_id", "turn_id")}
            receipt.update(complete=True, characters=len(result["speech_before"]))
            assert cli.post("/v1/presentation", json=receipt).json()["accepted"]


@pytest.mark.parametrize("authorize", [True, False])
def test_subjective_moment_needs_a_separate_source_and_full_review(tmp_path, authorize):
    model = Writer()
    req = body()
    line = "我把你的畫給表哥看了。"
    req["input"]["text"] = line

    async def batch(jobs):
        if len(jobs) == 6:
            answers = batch_result(["moment", "畫"], "嗯。", period="bond")
            answers[2] = "[0,6,2,3,-1,8,0,0]"
            return answers
        if "摘錄" in jobs[0][1]:
            assert authorize and jobs[0][1]["摘錄"] == line
            assert jobs[1][1]["台詞"] == "下次先問我。"
            return ["yes", "ok"]
        assert len(jobs) == 2 and jobs[0][1] == {"原句": line}
        return ["account" if authorize else "no", '["下次先問我。","still","sad","none"]']

    model.turn_batch = batch
    batch.grace_seconds = 1
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        result = cli.post("/v1/turns", json=req).json()
        assert result["speech_before"] == "下次先問我。"
        items = cli.get("/v1/memories", params={"profile_id": "case"}).json()["items"]
        assert [m["value"] for m in items if m["kind"] == "note"] == ([line] if authorize else [])
        assert not any(m["kind"] == "relationship" for m in items)
        if not authorize:
            assert not model.checked[-1].get("changes")
        snapshot = cli.get("/v1/state", params={"profile_id": "case"}).json()
        assert snapshot["relationship"]["trust"] == .75


def test_open_vocabulary_requires_literal_data_and_a_real_subject():
    from yining_agent.joint import _extraction

    def adapt(answer):
        packet = {"clauses": ["我姑姑愛吃香梨", "我喜歡石榴"]}
        return json.loads(_extraction(json.dumps(answer), packet, "other"))

    assert adapt([["other", "我姑姑", "水果", "香梨"], ["self", "水果", "石榴", "add"]]) == [
        "facts", .95, [0, "我姑姑", "", "水果", "add"], [1, "我", "", "水果", "add"]]
    assert adapt(["self", "水果", "芒果", "add"]) == ["chat"]
    assert adapt(["other", "我爺爺", "水果", "香梨"]) == ["chat"]



def test_only_the_invalid_vector_is_retried_and_named_dimensions_are_bound():
    from yining_agent.joint import assessed
    vector = dict(anger=8, joy=-3, sadness=2, calmness=-4, anxiety=1,
                  lingering_effect=7, intimacy=-1, relief=0)
    jobs = [("axes", {}, 48), ("changes", {}, 48)]
    seen = []

    async def batch(items):
        seen.append(items)
        return ["[8,-7,8,6,4,9,0,1]"]

    out = asyncio.run(assessed(batch, jobs, ("[8,-7,8,6,4,9,0,-1]", json.dumps([vector]))))
    assert len(seen) == len(seen[0]) == 1 and seen[0][0][0].startswith("axes")
    assert json.loads(out) == [[8, -7, 8, 6, 4, 9, 0, 1], [-3, 8, 2, 1, -4, 7, -1, 0]]


@pytest.mark.parametrize("bad", [[1] * 7, [True] * 8, [0, 0, 0, 0, 0, -1, 0, 0], [{"joy": 2}] * 8])
def test_malformed_feelings_cannot_create_an_emotional_update(bad):
    from yining_agent.joint import _vector
    with pytest.raises(ValueError):
        _vector(json.dumps(bad), True)



def test_unit_scale_feeling_is_not_lost_when_appraisal_uses_integers():
    from yining_agent.joint import _vector
    assert _vector("[0,0.8,0.6,0.5,-0.2,0.3,0.4,0.1]", True) == [0, 7, 5, 4, -2, 3, 4, 1]
    with pytest.raises(ValueError):
        _vector("[0,0.8,2,0.5,0.2,0.3,0.4,0.1]", True)


def test_ambiguous_repeated_subject_does_not_duplicate_report():
    from yining_agent.joint import _extraction
    packet = {"clauses": ["我同學阿樹愛吃栗子", "我不吃"]}
    raw = [["other", "阿樹", "食物", "栗子"], ["self", "食物", "栗子", "add"]]
    assert json.loads(_extraction(json.dumps(raw), packet, "chat")) == [
        "facts", .95, [0, "阿樹", "", "食物", "add"]]


@pytest.mark.parametrize("authorization", ["yes", "no"])
def test_open_topic_uses_primary_draft_and_independent_authorization(tmp_path, authorization):
    class Planner(Writer):
        async def events(self, payload):
            yield json.dumps({"topic": "水果", "speech": "我比較愛有點酸的。", "tone": "fond", "face": "happy"})

    model = Planner()
    req = body()
    req["input"]["text"] = "我最愛的水果是黃金奇異果。"

    async def batch(jobs):
        if len(jobs) == 6:
            return batch_result([["self", "偏好", "黃金奇異果", "add"]], "我也要。", period="other")
        assert jobs[0][1]["摘錄"] == req["input"]["text"]
        assert jobs[1][1]["台詞"] == "我比較愛有點酸的。"
        return [authorization, "ok"]

    model.turn_batch = batch
    batch.grace_seconds = 1
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        result = cli.post("/v1/turns", json=req).json()
        notes = cli.get("/v1/memories", params={"profile_id": "case"}).json()["items"]
        assert [n["value"] for n in notes if n["kind"] == "note"] == (
            [req["input"]["text"]] if authorization == "yes" else [])
        assert (result["speech_before"] == "我比較愛有點酸的。") == (authorization == "yes")



@pytest.mark.parametrize("malformed", [False, True])
def test_unsupported_recall_rewrites_without_exposing_the_premise(tmp_path, malformed):
    model = Writer()
    req = body()
    req["input"]["text"] = "你記得我們去石門峽谷嗎？"

    async def batch(jobs):
        if len(jobs) == 6:
            result = batch_result([], "峽谷的霧好大，我忘了其他的。", period="recall")
            if malformed:
                return [*result[:-1], '["我去過了。"] [], ["gentle"]']
            return result
        if len(jobs) == 1:
            assert jobs[0][1].keys() == {"心情"}
            assert "峽谷" not in str(jobs)
            return ["我想不太起來耶。"]
        assert jobs[1][1]["candidate"] == "我想不太起來耶。"
        return ["ok", "[false,true,false]"]

    model.turn_batch = batch
    batch.grace_seconds = 1
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        result = cli.post("/v1/turns", json=req).json()
        assert result["speech_before"] == "我想不太起來耶。"
        assert result["memory_refs"] == []


def test_uncited_draft_can_still_recover_a_supported_answer(tmp_path):
    model = Writer()
    count = 0

    async def batch(jobs):
        nonlocal count
        if len(jobs) == 6:
            count += 1
            if count == 1:
                return batch_result(["mine", .98, "咖啡", "add"], "咖啡喔，我也想喝。")
            return batch_result([], "我想不太起來。", period="recall")
        assert jobs[0][1].keys() == {"心情"}
        assert "咖啡" in jobs[1][1]["可引用"]["e0"][1]
        return ["我不太確定。", '["你喜歡咖啡。",["e0"]]']

    model.turn_batch = batch
    batch.grace_seconds = 1
    with TestClient(create_app(tmp_path / "case.db", provider=model)) as cli:
        first, second = body(), body()
        first["input"]["text"] = "我喜歡喝咖啡。"
        second["input"]["text"] = "我喜歡什麼飲料？"
        second["session_id"] = "next"
        cli.post("/v1/turns", json=first)
        result = cli.post("/v1/turns", json=second).json()
        assert result["speech_before"] == "你喜歡咖啡。"
        assert len(result["memory_refs"]) == 1
        assert model.checked[-1]["draft"]["refs"] == ["m0"]


def test_citing_player_quote_cannot_assign_it_to_the_character():
    from types import SimpleNamespace
    from yining_agent.attribution import verify_values

    candidates = [SimpleNamespace(kind="note", key="topic_餐點", report=None, value="我喜歡燻鮭魚。")]
    with pytest.raises(ValueError, match="wrong_speaker"):
        verify_values("現在我最喜歡燻鮭魚。", ["m0"], candidates)
    verify_values("你最喜歡燻鮭魚。", ["m0"], candidates)
    verify_values("我記得你喜歡燻鮭魚。", ["m0"], candidates)
    verify_values("我想先歇一下，小苗。", ["m0"], candidates)


def test_two_participant_quote_does_not_collapse_addressee_into_player():
    from types import SimpleNamespace
    from yining_agent.attribution import described

    statement = "我以後借《我和你》給同學會先問你。"
    record = SimpleNamespace(kind="note", report=None, value=statement, source_kind="attributed_user_statement")
    evidence = described(record)
    assert statement in evidence
    assert "我指玩家" in evidence and "你指以寧" in evidence


@pytest.mark.parametrize("mode", ["FullSystem", "NoMemory"])
def test_live_transport_does_not_depend_on_memory(tmp_path, mode):
    model = Writer()
    app = create_app(tmp_path / "case.db", mode=mode, provider=model)
    with TestClient(app) as cli:
        result = cli.post("/v1/turns", json=body(), headers=HEADERS)
        assert result.headers["content-type"].startswith("application/x-ndjson")
        opening, final = map(json.loads, result.text.splitlines())
        assert final["speech_before"] == opening["speech_before"] + model.tail
        if mode == "NoMemory":
            assert not app.state.core.dialogue.working.profiles
            assert not cli.get("/v1/memories?profile_id=case").json()["items"]


@pytest.mark.parametrize("vote", ["ok", "unauthorized"])
def test_cpu_preview_is_unavailable_until_approved_and_consumed_once(tmp_path, monkeypatch, vote):
    from yining_agent import speech
    from yining_agent.api import LocalSpeech
    monkeypatch.setattr(speech, "installed", lambda: True)
    monkeypatch.setattr(speech, "preload", lambda: None)
    rendered = []

    def chunks(body):
        rendered.append(body.text)
        yield bytes(512)

    monkeypatch.setattr(speech, "render", chunks)
    model = Writer()
    model.approvals = [vote]
    app = create_app(tmp_path / "case.db", provider=model, local_voice=True)
    with TestClient(app) as cli:
        preview = app.state.core.preview
        plan = cli.post("/v1/turns", json=body()).json()
        assert preview.last.result(timeout=2)[0] == bytes(512)
        assert rendered == [model.opening[0]]
        if vote != "ok":
            assert not preview.approved
            assert plan["provider"].startswith("fallback:")
            return
        voice = plan["speech_style"]
        audio = LocalSpeech(text=plan["speech_before"], tone=voice["tone"], locale="zh-CN",
                            rate=voice["rate"], pitch=voice["pitch"])
        assert preview.take(audio.model_copy(update={"tone": "still"})) is None
        assert preview.take(audio)[0] == bytes(512)
        assert preview.take(audio) is None
    assert preview.approved is None and preview.last is None


def test_direct_reader_validates_subject_timing_and_signed_affect():
    out = dict(who="other", event="none", confidence=.99, window="current", personal=False, search="飲品",
               facts=[[0, "我同學小竹", "水", "飲品", "add"]], action="none", target="", page="none",
               appraisal=[5, -2, 9, 1, 8, 2, 0, 0], feeling=[0, -2, 1, 0, 3, 4, 0, 1],
               intent=["", "聊天", ""])
    model = Writer()

    async def complete(job):
        return json.dumps(out, ensure_ascii=False)

    model._complete = complete
    packet = dict(player="我同學小竹愛喝水", clauses=["我同學小竹愛喝水"], vocabulary=["水"], state={},
                  continuity={}, recent=[], character={"limits": []},
                  scene={k: [] for k in ("objects", "pointing", "senses", "day", "told")})
    result = asyncio.run(live.read_turn(model, packet))
    assert result.claims[0].owner == "我同學小竹" and result.quote == packet["player"]
    assert result.feeling.anger == -2 and result._period == "current"
    out["facts"] = [[0, "我自己", "咖啡", "飲品", "add"]]
    packet.update(player="我自己喜歡咖啡", clauses=["我自己喜歡咖啡"])
    result = asyncio.run(live.read_turn(model, packet))
    assert result.claims[0].owner == "我" and result.speaker == "self"
    for who, event, owner, value, text, operation in [
        ("other", "none", "我", "月白", "我的水壺是月白色", "add"),
        ("self", "recall", "我", "雨舟", "我把水壺取名叫雨舟", "add"),
        ("self", "clarification", "我", "小港", "我把水壺改名叫小港", "update"),
    ]:
        out.update(who=who, event=event, facts=[[0, owner, value, "水壺", operation]])
        packet.update(player=text, clauses=[text])
        result = asyncio.run(live.read_turn(model, packet))
        assert result.speaker == "self" and result.event == "none"
        assert result.claims[0].preference == "" and result.claims[0].operation == operation
    packet.update(player="我室友的水壺是月白色", clauses=["我室友的水壺是月白色"])
    out.update(who="other", event="none", facts=[[0, "我", "月白", "水壺", "add"]])
    assert asyncio.run(live.read_turn(model, packet)).speaker == "other"
    out["facts"][0][1] = "我室友"
    assert asyncio.run(live.read_turn(model, packet)).claims[0].owner == "我室友"
    packet.update(player="我的室友的水壺是月白色", clauses=["我的室友的水壺是月白色"])
    assert asyncio.run(live.read_turn(model, packet)).claims[0].owner == "我的室友"
    out["facts"][0][2] = "虛構的名字"
    assert not asyncio.run(live.read_turn(model, packet)).claims
    out["feeling"][2] = 99
    with pytest.raises(ValueError):
        asyncio.run(live.read_turn(model, packet))
