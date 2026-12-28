"""End-to-end evidence protocol tests. Only the remote model and room are simulated."""
import json
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from test_api import feedback
from test_live import body
from yining_agent import agenda, episodes
from yining_agent.api import create_app
from yining_agent.memory import MemoryStore
from yining_agent.memory.context import directory
from yining_agent.memory.ledger import Assertion, apply, at
from yining_agent.providers import ChatProvider
from yining_agent.contracts import TurnRequest


class Stage(ChatProvider):
    def __init__(self, notes=True):
        super().__init__("http://127.0.0.1/v1", "fixture", output="live", notes=notes)
        self.reader = None
        self.packet = {}
        self.input = {}
        self.line = {}
        self.review = {}
        self.requests = 0

    async def _complete(self, job):
        system = job["messages"][0]["content"]
        from yining_agent import reading_recovery, source_scope
        if system.startswith(episodes.BOUNDARY + source_scope.PROMPT):
            self.source_view = json.loads(job["messages"][-1]["content"])
            return json.dumps(getattr(self, "source_vote", dict(owner="unclear", presentation="unspecified")))
        if system.startswith(episodes.BOUNDARY + source_scope.QUESTION_ONLY):
            return json.dumps(dict(question="other", questions=[]))
        if system == reading_recovery.reassess("confirmed_event"):
            self.reclassified = json.loads(job["messages"][-1]["content"])["confirmed_event"]
            return json.dumps(getattr(self, "reappraisal", {
                "appraisal": [8, -6, 9, 7, 3, 8, 0, 4],
                "feeling": [-4, 3, 5, 2, -3, 6, -2, 0], "reliability": -5}))
        if system.startswith(episodes.READ):
            self.packet = json.loads(job["messages"][-1]["content"])
            return json.dumps(self.input)
        from yining_agent import adjudication
        if system.startswith(episodes.BOUNDARY + adjudication.INPUT):
            self.review_input = json.loads(job["messages"][-1]["content"])
            audit = dict(agent="player", recipient="yining", quote=self.review_input["player"],
                         parent=self.input.get("link", ""))
            schema = adjudication.InputAudit
        elif system.startswith(episodes.BOUNDARY + adjudication.NAMED_POINT):
            return json.dumps(getattr(self, "named_point", dict(target="", quote="", immediate=False,
                                                                 sole_request=False, unconditional=False)))
        elif system.startswith(episodes.BOUNDARY + adjudication.RELATION):
            return json.dumps(getattr(self, "arbitration", {"event": "none"}))
        elif system.startswith(episodes.BOUNDARY + adjudication.ABSTENTION):
            return json.dumps(self.stance)
        elif system.startswith(episodes.BOUNDARY + adjudication.ALTERNATIVES):
            # The isolated generator receives no player context. This fixture
            # supplies one scripted line per turn, so every attempt repeats it.
            # A test of a fresh variant must also mock its independent review.
            assert json.loads(job["messages"][-1]["content"]) == {}
            return json.dumps(dict(options=[self.line["speech"]] * 3))
        else:
            from yining_agent import speech_scope
            assert system.startswith((episodes.BOUNDARY + adjudication.SPEECH, episodes.BOUNDARY + speech_scope.SCOPE))
            audit = dict(personal="none", roles="aligned", answers=self.line["refs"], life=[])
            schema = adjudication.SpeechAudit
        if schema is adjudication.SpeechAudit and self.input.get("action") == "recommend":
            audit["request"] = getattr(self, "request", "recommend")
        audit.update({k: v for k, v in self.review.items() if k in schema.model_fields})
        if schema is adjudication.InputAudit:
            audit.update(getattr(self, "secondary", {}))
        return json.dumps(audit)

    async def events(self, job):
        if job["messages"][0]["content"].startswith(episodes.READ):
            yield await self._complete(job)
            return
        self.requests += 1
        self.actor_policy = job["messages"][0]["content"]
        self.actor_input = json.loads(job["messages"][-1]["content"])
        yield json.dumps(self.line)


@contextmanager
def app(path=":memory:", day=1, notes=True, mode="FullSystem"):
    model = Stage(notes)
    with TestClient(create_app(path, provider=model, mode=mode, local_voice=False)) as client:
        if day:
            command(client, day - 1, "next" if day > 1 else "start")
        yield client, model


def command(c, day, cmd):
    res = c.post("/v1/dates", json=dict(command=cmd, profile_id="case", session_id="session", day=day))
    res.raise_for_status()


def ask(c, m, text, *, day=1, event="none", link="", facts=(), spoken="我聽到了，讓我想想。", refs=(),
        verdict="ok", source="text", who="self", plan=None, task="", update=None, receipt=False,
        action="none", target="", recall=False, grounded="present", approved=True, move="speak"):
    req = body()
    req.update(date_number=day, input=dict(text=text, source=source))
    m.input = dict(who=who, confidence=.99, event=event, link=link, facts=list(facts), recall=recall,
                   select=list(refs), appraisal=[9, -8, 9, 7, 5, 7, 5, 2], feeling=[0, 5, 0, 1, 0, 7, 0, 1],
                   reliability=-6, plan=plan or ["none", "", "", "", 0], action=action, target=target)
    m.input.update(update or {})
    m.line = dict(speech=spoken, refs=list(refs), move=move, tone="soft", face="neutral",
                  strength=.5, gesture="nod", gaze="player", movement="stay", task=task)
    m.review = dict(approved=list(range(len(facts))) if approved else [], event=event if approved else "none", mind=approved,
                    speech=verdict, action=approved, coverage=True, grounded=grounded)
    res = c.post("/v1/turns", json=req, headers={"Accept": "application/x-ndjson"})
    assert res.status_code == 200, res.text
    frames = list(map(json.loads, res.text.splitlines()))
    if receipt:
        ack = dict(profile_id="case", session_id="session", turn_id=req["turn_id"],
                   complete=True, characters=len(frames[-1]["speech_before"]))
        assert c.post("/v1/presentation", json=ack).json()["accepted"]
    trace = c.get("/v1/trace/" + req["turn_id"], params={"profile_id": "case"}).json()
    assert trace["flow"] == "episodes"
    return trace, frames, req


def memories(c):
    return c.get("/v1/memories", params=dict(profile_id="case")).json()["items"]


def state(c):
    return c.get("/v1/state", params=dict(profile_id="case")).json()


@pytest.mark.parametrize("verdict", ["ok", "ooc", "unsupported"])
def test_input_is_independent_idempotent_and_cannot_execute_discarded_actions(verdict):
    with app() as (c, m):
        tr, frames, req = ask(c, m, "我承認是我故意失約。", event="breach", verdict=verdict,
                              action="inspect", target="book_01")
        assert tr["confirmed_input"] and state(c)["relationship"]["trust"] < .75
        if verdict != "ok":
            assert tr["phase"] == "input_only" and not frames[0]["actions"]
        assert c.post("/v1/turns", json=req).status_code == 200
        assert sum(x["value"] == "breach" for x in memories(c)) == 1


def test_invalid_plan_cannot_erase_a_valid_event():
    with app() as (c, m):
        tr, _, _ = ask(c, m, "我承認我故意失約了。", event="breach", plan=["defer", "", "", "", ""])
        assert tr["ignored_optional"] == "plan" and tr["story_event"] == "breach"


def test_rejected_input_does_not_leak_into_state():
    with app() as (c, m):
        tr, _, _ = ask(c, m, "我說過我失約。", event="breach", approved=False)
        assert not tr["confirmed_input"] and not memories(c)


@pytest.mark.parametrize("consent", [False, True])
def test_novel_promise_survives_restart_without_synthetic_testimony(tmp_path, consent):
    db = tmp_path / "dates.db"
    with app(db, notes=consent) as (c, m):
        ask(c, m, "我答應下次一起去挑花。", event="promise")
        command(c, 1, "end")
    with app(db, day=2, notes=consent) as (c, m):
        ask(c, m, "昨天我答應了什麼？", day=2, who="question")
        evidence = str(m.packet["evidence"])
        assert "看書" not in evidence
        assert ("挑花" in evidence) == consent


def test_an_apology_must_name_the_correct_open_issue():
    with app() as (c, m):
        ask(c, m, "我故意失約了。", event="breach", spoken="我還在等呢。")
        ask(c, m, "我承認我背叛了你。", event="betrayal", spoken="給我點時間。")
        ask(c, m, "對不起。", event="apology", spoken="你是指哪次？")
        assert not any(x["value"] == "apology" for x in memories(c))
        link = next(k for k, v in m.packet["evidence"].items() if v["event"] == "breach")
        # Handles are query-dependent. Use the same request to obtain the current view.
        text = "我為那次失約道歉。"
        core = c.app.state.core
        with core.store.transaction() as db:
            view = directory(db, "case", core.store.list(db, "case"), text, 1, True, core.store.now())
            link = next(k for k, v in view.evidence.items() if v["event"] == "breach")
        before = state(c)["relationship"]["trust"]
        ask(c, m, text, event="apology", link=link)
        events = {x["value"]: x for x in memories(c) if x["kind"] == "relationship"}
        assert events["apology"]["related_event_ids"] == [events["breach"]["id"]]
        with core.store.transaction() as db:
            rows = core.store.list(db, "case")
            for consent in (True, False):
                later = directory(db, "case", rows, "你上次因為什麼道歉？", 2, consent, core.store.now())
                apology = next(r for r in later.evidence.values() if r.get("event") == "apology")
                if consent:
                    assert len(apology["parents"]) == 1
                    parent = apology["parents"][0]
                    assert later.evidence[parent]["event"] == "breach"
                    assert later.evidence[parent]["source"] == "我故意失約了。"
                else:
                    assert "parents" not in apology and not apology["source"]

        assert state(c)["relationship"]["trust"] == pytest.approx(before)


def test_four_versions_retraction_and_middle_date(tmp_path):
    store = MemoryStore(tmp_path / "timeline.db")
    with store.transaction() as db:
        for day, color in enumerate(("墨綠", "紅棕", "杏黃", "鉛灰", "橘紅"), 1):
            data = body()
            data.update(date_number=day, input=dict(text=f"版畫底色是{color}", source="text"))
            req = TurnRequest.model_validate(data)
            operation = "add" if day == 1 else "correct" if day == 5 else "update"
            result = apply(store, db, req, Assertion("版畫", "底色", color, operation), True)
            assert result == operation.upper()
        rows = store.list(db, "case", history=True)
        assert len({m.binding.slot for m in rows}) == 1
        for scope, day, literal in (("first", 0, "墨綠"), ("current", 0, "橘紅"),
                                    ("former", 0, "杏黃"), ("day", 2, "紅棕")):
            assert [m.binding.literal for m in at(rows, scope, day)] == [literal]
        assert not at(rows, "day", 4)
        assert len(at(rows, "history")) == 4


def test_multi_person_and_duplicate_short_names_even_if_judge_agrees():
    with app() as (c, m):
        tr, _, _ = ask(c, m, "我室友小路養刺蝟，學妹小路養天竺鼠，我養松鼠。",
                       facts=[("室友小路", "寵物", "刺蝟", "add", ""),
                              ("學妹小路", "寵物", "天竺鼠", "add", ""),
                              ("我", "寵物", "松鼠", "add", "")])
        assert tr["fact_results"] == ["ADD"] * 3
        tr, _, _ = ask(c, m, "小路養什麼？", who="question", recall=True,
                       refs=["e0"], spoken="刺蝟啊。", grounded="memory")
        assert tr["error"] == "review_owner"


@pytest.mark.parametrize("complete", [True, False])
def test_plan_needs_a_receipt_and_persists_beyond_wording_cache(tmp_path, complete):
    path = tmp_path / "plan.db"
    with app(path) as (c, m):
        ask(c, m, "下次有空就聊聊版畫。", plan=["propose", "", "聊版畫", "有空時", 2])
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        ask(c, m, "今天有空。", day=2, plan=["pursue", "g0", "", "", 2],
            task="g0", spoken="上回提的版畫，想從哪張看起？", receipt=complete)
        assert m.packet["continuity"]["opportunities"]["g0"]["available"]
        with c.app.state.core.store.transaction() as db:
            db.execute("DELETE FROM delivered")
        command(c, 2, "end")
    with app(path, 3) as (c, m):
        ask(c, m, "午安。", day=3)
        plans = m.packet["continuity"]["opportunities"]
        if complete:
            assert not plans
        else:
            assert plans["g0"]["progress"] == "interrupted" and plans["g0"]["attempts"] == 1


@pytest.mark.parametrize("status", ["succeeded", "failed"])
def test_action_goal_waits_for_world_outcome_not_delivery(status):
    with app() as (c, m):
        ask(c, m, "等一下陪我翻第一本書。", plan=["propose", "", "翻書", "得空時", 1])
        tr, frames, req = ask(c, m, "現在就看第一本。", plan=["pursue", "g0", "", "", 1],
                              task="g0", spoken="那就看看吧。", receipt=True,
                              action="inspect", target="book_01")
        assert not tr["error"] and frames[-1]["actions"]
        result = feedback(frames[-1], status=status)
        result.update(profile_id=req["profile_id"], session_id=req["session_id"])
        assert c.post("/v1/actions/results", json=result).json()["status"] == status
        ask(c, m, "後來呢？", who="question")
        assert bool(m.packet["continuity"]["opportunities"]) == (status != "succeeded")
        assert any(x["kind"] == "episode" for x in memories(c)) == (status == "succeeded")


@pytest.mark.parametrize("who", ["none", "self", "sensor"])
def test_ambient_source_determines_the_speaker_without_granting_testimony(who):
    with app() as (client, model):
        trace, _, _ = ask(client, model, "…", source="ambient", who=who, move="wait", spoken="")
        assert trace["input_scope"] == "sensor"
        assert not trace.get("reading_retry_field") and not trace["fact_results"]


@pytest.mark.parametrize("move", ["offer", "watch", "wait"])
def test_ambient_discretion_cannot_create_player_testimony(move):
    with app() as (c, m):
        tr, frames, req = ask(c, m, "…", source="ambient", who="self", event="betrayal",
                              action="lamp_on", target="lamp_01", move=move,
                              spoken="你想聽聽我的點子嗎？" if move == "offer" else "")
        assert tr["policy"] == "initiative" and m.actor_policy == episodes.INITIATIVE
        expected = dict(zip(episodes.AffectFields._fields, m.input["feeling"], strict=True))
        assert m.actor_input["initiative"]["feeling"] == expected
        assert "玩家剛說" not in m.actor_input
        assert not tr["error"] and frames[0]["initiative"] == move
        assert not frames[0]["actions"] and not tr["story_event"]
        assert not [x for x in memories(c) if x["kind"] != "reflection"]


def test_malformed_fact_preserves_confirmed_sibling_and_review_indices():
    with app() as (c, m):
        tr, _, _ = ask(c, m, "我叫這棵樹星野。", facts=[["bad"], ["樹", "名字", "星野", "add", ""]])
        assert tr["invalid_claims"] == [0]
        assert tr["fact_results"] == ["ADD"] and tr["coverage_retry"]


@pytest.mark.parametrize("notes,mode", [(False, "FullSystem"), (True, "NoMemory")])
def test_no_unconsented_open_notes_or_goals(notes, mode):
    with app(notes=notes, mode=mode) as (c, m):
        tr, _, _ = ask(c, m, "我把這隻鴨叫石筆。", facts=[["鴨", "名字", "石筆", "add", ""]],
                       plan=["propose", "", "問石筆", "午飯後", 2])
        assert tr["claims"] == ["consent"]
        assert "石筆" not in str(memories(c))
        if mode == "NoMemory":
            ask(c, m, "你叫牠什麼？", who="question")
            assert not m.packet["recent"] and not m.packet["evidence"] and not memories(c)


def test_verified_stream_does_not_turn_a_prefix_into_completed_speech():
    with app() as (c, m):
        text = "我本來想給你看的。剛好現在有空。"
        tr, frames, _ = ask(c, m, "有畫給我看嗎？", spoken=text, receipt=True)
        assert [f["speech_before"] for f in frames] == ["我本來想給你看的。", text]
        assert len({f["plan_id"] for f in frames}) == 1
        assert not tr["error"]


def test_writer_transport_failure_cannot_erase_confirmed_input():
    async def broken(job):
        if job["messages"][0]["content"].startswith(episodes.READ):
            yield await m._complete(job)
            return
        raise TimeoutError

    with app() as (c, m):
        m.events = broken
        tr, _, _ = ask(c, m, "新歌叫做大潮。", facts=[["新歌", "名字", "大潮", "add", ""]])
        assert tr["phase"] == "input_only" and tr["fact_results"] == ["ADD"]
        assert tr["error"] == "timeout" and not any(r["kind"] == "episode" for r in memories(c))


def test_unrelated_predecessor_cannot_cross_bind_a_new_entity():
    with app() as (c, m):
        ask(c, m, "舍友喬恩喜歡橘色。", who="other", facts=[["舍友喬恩", "顏色", "橘色", "add", ""]])
        tr, _, _ = ask(c, m, "同事喬恩喜歡白色。", who="other",
                       facts=[["同事喬恩", "顏色", "白色", "add", "e0"]])
        assert tr["fact_results"] == ["ADD"]
        records = [x for x in memories(c) if x.get("binding")]
        assert len({x["binding"]["entity"] for x in records}) == 2
        assert all(not x["supersedes_id"] for x in records)


def test_wrongly_proposed_retraction_needs_independent_agreement():
    with app() as (c, m):
        ask(c, m, "哨子叫清晨。", facts=[["哨子", "名稱", "清晨", "add", ""]])
        tr, _, _ = ask(c, m, "哨子換名叫清風。", facts=[["哨子", "名稱", "清風", "correct", "e0"]])
        assert tr["fact_results"] == ["UPDATE"]


def test_failed_subject_is_reinterpreted_in_isolation():
    with app() as (c, m):
        initial = m._complete

        async def repair(job):
            if job["messages"][0]["content"].startswith(episodes.READ) and "invalid" in job["messages"][1]["content"]:
                m.input["facts"] = [["同事芝芝", "球類", "排球", "add", ""]]
                m.input["who"] = "other"
            return await initial(job)

        m._complete = repair
        tr, _, _ = ask(c, m, "我的同事芝芝喜歡排球。", facts=[["我", "球類", "排球", "add", ""]])
        assert tr["coverage_retry"] and tr["fact_results"] == ["ADD"]
        assert next(x for x in memories(c) if x.get("binding"))["binding"]["subject"] == "同事芝芝"


def test_no_affect_fabricated_if_only_objective_event_approved():
    with app() as (c, m):
        initial = m._complete

        async def event_only(job):
            m.review["mind"] = False
            return await initial(job)

        m._complete = event_only
        before = state(c)
        ask(c, m, "我承認我背叛了你。", event="betrayal")
        assert any(x["value"] == "betrayal" for x in memories(c))
        assert state(c)["relationship"] == before["relationship"]
        assert state(c)["affect"] == before["affect"]


def test_voice_and_review_have_distinct_role_views():
    from yining_agent.perspective import views, dialogue

    evidence = {"e0": {"subject": "我", "value": "松鼠"},
                "e1": {"subject": "我的家人", "value": "森林"},
                "e2": {"event": "breach", "source": "我故意遲到了"}}
    result = views(evidence)
    assert result["e0"]["subject"] == "玩家本人"
    assert result["e1"]["subject"] == "玩家的家人"
    assert result["e2"]["actor"] == "玩家" and result["e2"]["玩家原話"] == evidence["e2"]["source"]
    assert evidence["e0"]["subject"] == "我"
    assert dialogue([{"player": "我遲到了", "yining": "我還在等"}]) == [
        ["玩家", "我遲到了"], ["以寧", "我還在等"]]


def test_role_reversal_discards_speech_independently_from_player_event():
    with app() as (c, m):
        initial = m._complete

        async def reversed_actor(job):
            m.review["roles"] = "swapped"
            return await initial(job)

        m._complete = reversed_actor
        tr, _, _ = ask(c, m, "我承認我失約。", event="breach", spoken="是我忘了去。")
        assert tr["error"] == "review_owner" and tr["phase"] == "input_only"
        assert sum(x["value"] == "breach" for x in memories(c)) == 1


def test_second_subject_span_requires_a_real_mention():
    with app() as (c, m):
        initial = m._complete

        async def precise(job):
            m.review["subjects"] = {"0": "風車", "1": "未提及的演員"}
            return await initial(job)

        m._complete = precise
        ask(c, m, "我把風車取名星芒，我喜歡白色。",
            facts=[["我", "名稱", "星芒", "add", ""], ["我", "顏色", "白色", "add", ""]])
        facts = {x["binding"]["subject"]: x["binding"]["literal"] for x in memories(c) if x.get("binding")}
        assert facts == {"風車": "星芒", "我": "白色"}


@pytest.mark.parametrize("text,first,second,expected", [
    ("我很珍惜妳。", {}, {}, False),
    ("我一直对你心动。", dict(affection_target="partner", target_span="你"),
     dict(affection_target="third_party", target_span="你"), False),
    ("同学约我去看展。", dict(affection_target="third_party", target_span="林学姐"),
     dict(affection_target="third_party", target_span="林学姐"), False),
    ("我和小林说我对小贺动心了。", dict(affection_target="third_party", target_span="小林"),
     dict(affection_target="third_party", target_span="小贺"), False),
    ("我對攝影社的學長有戀愛的感覺。", dict(affection_target="third_party", target_span="學長"),
     dict(affection_target="third_party", target_span="学长"), True),
])
def test_attraction_requires_independent_object_of_affection(text, first, second, expected):
    with app() as (client, model):
        before = client.get("/v1/state/insight?profile_id=case").json()
        model.secondary = second
        trace, _, _ = ask(client, model, text, event="attraction", update=first)
        assert (trace["story_event"] == "attraction") is expected
        assert any(row["value"] == "attraction" for row in memories(client)) is expected
        after = client.get("/v1/state/insight?profile_id=case").json()
        if not expected:
            assert trace["event_check"] == "unverified_affection_target"
            assert after == before


def test_partner_care_can_carry_forward_without_a_rival():
    with app() as (client, model):
        model.secondary = dict(affection_target="partner")
        trace, _, _ = ask(client, model, "以寧，能和妳在一起我很開心。", event="care",
                          update=dict(affection_target="partner", reliability=1,
                                      appraisal=[9, 8, 9, 2, 8, 6, 0, 0],
                                      feeling=[6, 0, 0, -2, 3, 5, 2, 0]))
        assert trace["story_event"] == "care"
        delta = trace["relationship_delta"]
        assert delta["trust"] > 0 and delta["emotional_jealousy"] == 0
        trust = client.get("/v1/state?profile_id=case").json()["relationship"]["trust"]
        command(client, 1, "end")
        command(client, 1, "next")
        assert client.get("/v1/state?profile_id=case").json()["relationship"]["trust"] == trust


@pytest.mark.parametrize("first,second,closes", [
    ("same_day", "same_day", True),
    ("same_day", "later", False),
    ("later", "later", False),
    ("unknown", "same_day", False),
])
def test_same_day_completion_requires_agreement_on_window(first, second, closes):
    with app() as (client, model):
        model.secondary = dict(promise_window=second)
        ask(client, model, "我答應你今天把底片送洗。", event="promise", update=dict(promise_window=first))
        model.secondary = {}
        trace, _, _ = ask(client, model, "我答應的底片剛才已經送洗好了。", event="fulfillment",
                          link="e0", update=dict(outcome="external_report", reliability=6))
        assert (trace["story_event"] == "fulfillment") is closes
        assert any(row["value"] == "fulfillment" for row in memories(client)) is closes
        assert (trace["relationship_delta"]["trust"] > 0) is closes


def test_incomplete_reader_stream_retries_before_committing_once():
    with app() as (client, model):
        stream = model.events
        calls = 0

        async def interrupted(job):
            nonlocal calls
            if job["messages"][0]["content"].startswith(episodes.READ):
                calls += 1
                if calls == 1:
                    yield '{"who":"self",'
                    raise ValueError("incomplete stream")
            async for chunk in stream(job):
                yield chunk

        model.events = interrupted
        trace, _, _ = ask(client, model, "我很珍惜和妳在一起的時間。", event="care")
        assert calls == 2 and trace["story_event"] == "care"
        assert sum(row["value"] == "care" for row in memories(client)) == 1
