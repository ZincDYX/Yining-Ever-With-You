"""End-to-end scripted provider, real HTTP handlers, verification and SQLite."""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from test_live import Writer, body
from yining_agent import grounding, interpret, live
from yining_agent.api import create_app
from yining_agent.memory import MemoryStore
from yining_agent.memory.subjects import bound_to
from yining_agent.providers import ChatProvider


def reading(**fields):
    data = dict(who="self", event="none", confidence=.98, window="current", personal=False,
                search="", facts=[], action="none", page="none", target="", intent=["", "", ""],
                appraisal=[6, -5, 9, 6, 5, 7, 0, 2], feeling=[0, 3, 1, 0, 0, 5, 0, 1])
    return {**data, **fields}


class Direct(Writer):
    async def perform(self, schema, instruction, packet):
        if schema.__name__ == "Performance":
            return schema(move="speak", strength=.65, **dict(zip(list(live.Utterance.model_fields)[:-1],
                                                                  self.opening[:-1])))
        return await ChatProvider.perform(self, schema, instruction, packet)

    def __init__(self):
        super().__init__()
        self.rows = []
        self.reads = []
        self.opening = ["我在聽。", [], "soft", "neutral", "nod", "player", "stay", False]
        self.approvals = ["ok"] * 12

    async def _complete(self, payload):
        if payload["messages"][0]["content"].startswith(live.SCOPE):
            self.reads.append(payload["messages"])
            row = self.rows.pop(0)
            return row if isinstance(row, str) else json.dumps(row, ensure_ascii=False)
        return await super()._complete(payload)


def ask(client, model, text, *rows, reply="我在聽。", refs=()):
    model.rows = list(rows)
    model.calls = 0
    model.opening[0:2] = [reply, list(refs)]
    req = body()
    req["input"]["text"] = text
    plan = client.post("/v1/turns", json=req).json()
    trace = client.get("/v1/trace/" + req["turn_id"], params={"profile_id": "case"}).json()
    return plan, trace


def records(client):
    return client.get("/v1/memories", params={"profile_id": "case"}).json()["items"]


def test_bad_field_reread_is_input_only_and_saves_both_fact_and_emotion(tmp_path):
    model = Direct()
    good = reading(facts=[[0, "我", "", "口琴", "add"]])
    bad = {**good, "confidence": None, "intent": ["privateBad", "", ""]}
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        plan, trace = ask(client, model, "我給我的口琴取名叫白舟。", bad, good)
        assert trace["reading_retry_field"] == "confidence" and trace["reading_recovered"]
        assert "privateBad" not in str(trace) + str(model.reads[-1])
        assert plan["provider"].startswith("chat:") and trace["operation"] == "ADD"
        assert any("白舟" in r["value"] for r in records(client))
        assert client.get("/v1/state", params={"profile_id": "case"}).json()["affect"]["anger"] > 0


def test_bad_reading_never_grants_permission_or_fabricates_mood(tmp_path):
    model = Direct()
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        plan, trace = ask(client, model, "我故意失約了。", "{", reading(event="breach", feeling=[100] * 8))
        assert plan["provider"].startswith("fallback:")
        assert trace["reading_retry_field"] == "structure" and trace["reading_failed_field"]
        assert len(model.reads) == 2 and not model.checked and not records(client)


def test_recovered_breach_requires_review_and_is_applied_once(tmp_path):
    model = Direct()
    valid = reading(event="breach")
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        _, trace = ask(client, model, "我故意失約了。", reading(event="breach", appraisal=[]), valid)
        assert trace.get("story_event") == "breach" and trace.get("reading_recovered")
        assert trace["review_path"] == "judge"
        assert sum(m["value"] == "breach" for m in records(client)) == 1


def test_only_exact_scalar_normalization_and_optional_prose_can_be_repaired_locally():
    row = reading(confidence="0.91", intent=None, feeling=[1., "0", -3, 0, 1, 5, 0, 0])
    parsed = interpret.canonical(json.dumps(row))
    assert parsed["feeling"][:3] == [1, 0, -3]
    assert parsed["intent"] == ["", "", ""] and parsed["confidence"] == .91
    for k, value in (("confidence", True), ("appraisal", [1.2] * 8), ("facts", {}), ("feeling", None)):
        with pytest.raises(interpret.InvalidField):
            interpret.canonical(json.dumps({**row, k: value}))


@pytest.mark.parametrize("line,expected", [
    ("我給我的水壺取名叫泡泡", True), ("我給我的室友取名叫泡泡", False),
    ("我和我同學都喜歡咖啡", False), ("我說我喜歡紅茶", False),
])
def test_repeat_subject_is_not_a_second_speaker(line, expected):
    assert bool(bound_to("我", line)) == expected


def test_omitted_subject_in_update_keeps_complete_source(tmp_path):
    model = Direct()
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        _, trace = ask(client, model, "最近我換了口味，最喜歡看小說。",
                       reading(facts=[[1, "我", "小說", "讀物", "add"]]))
        assert trace["operation"] == "ADD"
        assert any(r["value"] == "小說" for r in records(client))


def test_version_scope_reselects_current_previous_and_original_after_reopening(tmp_path):
    path = tmp_path / "p.db"
    store = MemoryStore(path)
    with store.transaction() as db:
        for i, word in enumerate(("山嵐", "藍海", "木葉")):
            store.remember_note(db, "p", "s", str(i), "topic_提琴", "我的提琴叫" + word,
                                "UPDATE" if i else "ADD")
    store = MemoryStore(path)
    with store.transaction() as db:
        rows = store.list(db, "p", history=True)
        for text, expected in [("我的提琴現在叫什麼？", "木葉"),
                               ("上次改名前叫什麼？", "藍海"), ("最早是什麼名字？", "山嵐")]:
            eligible = grounding.select(rows, grounding.bounds(text), text, store.now(), True)
            assert [x.value for x in eligible] == ["我的提琴叫" + expected]


@pytest.mark.parametrize("reply,pick,fast", [
    ("咖啡。", "咖啡", True), ("咖啡，我也喜歡。", "咖啡", False), ("咖啡。", "奶茶", False),
])
def test_exact_extraction_needs_two_independent_agreements(tmp_path, reply, pick, fast):
    model = Direct()
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        ask(client, model, "我最喜歡喝咖啡。", reading(facts=[[0, "我", "咖啡", "飲料", "add"]]))
        model.checked.clear()
        plan, trace = ask(client, model, "我最喜歡喝什麼？",
                          reading(who="question", personal=True, search="飲料", pick=["e0", pick]),
                          reply=reply, refs=["e0"])
        assert plan["memory_refs"] and trace["review_path"] == ("independent_extract" if fast else "judge")
        assert len(model.checked) == int(not fast)


def test_non_applicable_claim_never_erases_reviewed_event_or_becomes_a_note(tmp_path):
    model = Direct()
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        data = reading(event="breach", facts=[[0, "我", "", "閱讀", "promise"]])
        plan, trace = ask(client, model, "我故意失約了。", data)
        assert plan["provider"].startswith("chat:") and trace["story_event"] == "breach"
        assert not any(r["kind"] == "note" for r in records(client))
        assert len(model.checked) == 1


def test_bad_visual_hint_can_only_remove_motion():
    from yining_agent.acting import Performance
    data = dict(move="speak", speech="我需要想一下。", refs=[], tone="still", strength=.67,
                gaze="player", movement="teleport", face="neutral", gesture="still")
    p = interpret.performance(Performance, data)
    assert (p.gesture, p.movement, p.tone) == ("none", "stay", "still")
    with pytest.raises(ValueError):
        interpret.performance(Performance, dict(data, refs=["m0", 1]))
    with pytest.raises(ValueError):
        interpret.performance(Performance, dict(data, move="jump"))


def test_ambiguous_shortened_object_key_must_not_choose_a_sibling():
    store = MemoryStore(":memory:")
    with store.transaction() as db:
        for i, label in enumerate(("銀色投影機", "白色投影機")):
            store.remember_note(db, "p", "s", str(i), "topic_" + label, f"我的{label}叫風鈴{i}", "ADD")
        result = store.remember_note(db, "p", "s", "c", "topic_投影機", "我的投影機改名叫月臺", "UPDATE")
        assert result == "CLARIFY" and len(store.list(db, "p")) == 2


def test_unverified_or_disputed_speech_cannot_write_even_after_successful_reread(tmp_path):
    model = Direct()
    model.approvals = ["unauthorized"]
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        plan, trace = ask(client, model, "我愛喝紅茶。", "{}", reading(facts=[[0, "我", "紅茶", "飲料", "add"]]))
        assert trace["reading_recovered"] and plan["provider"].startswith("fallback:")
        assert not records(client)


@pytest.mark.parametrize("word,can_write", [("白舟", True), ("虛構", False)])
def test_rebind_only_one_literal_object_before_final_review(tmp_path, word, can_write):
    model = Direct()
    model.approvals = [json.dumps(dict(owner="我", object="口琴", value=word, operation="add")), "ok"]
    wrong_index = reading(facts=[[1, "我", "", "口琴", "add"]])
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        _, trace = ask(client, model, "我給我的口琴取名叫白舟。", wrong_index)
        assert bool(trace.get("subject_rebound")) == can_write
        assert any("白舟" in r["value"] for r in records(client)) == can_write
        assert len(model.checked) == 2 and trace["review_path"] == "judge"


def test_unattributed_guess_cannot_pass_as_uncertainty(tmp_path):
    model = Direct()
    verdict = json.dumps(dict(evidence_answers_question=False, expresses_uncertainty=True,
                              adds_claim=True, in_character=True))
    model.approvals = [verdict, verdict]
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        plan, trace = ask(client, model, "我家小貓叫什麼名字？", reading(who="question", personal=True),
                          reply="好像是藍莓？")
        assert plan["provider"].startswith("fallback:") and trace["error"] == "review_unsupported"
        assert not records(client)


def test_same_named_person_wrong_property_is_not_citable(tmp_path):
    model = Direct()
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        _, tr = ask(client, model, "我同學小瑾最喜歡喝綠茶。",
                    reading(who="other", facts=[[0, "我同學小瑾", "綠茶", "飲料", "add"]]))
        assert tr["operation"] == "ADD"
        model.approvals = [json.dumps(dict(evidence_answers_question=False, expresses_uncertainty=True,
                                          adds_claim=True, in_character=True))] * 2
        plan, trace = ask(client, model, "小瑾喜歡聽什麼音樂？",
                          reading(who="question", personal=True, search="音樂", pick=["e0", "綠茶"]),
                          reply="綠茶。", refs=["e0"])
        assert trace["queried_property"] == "music"
        assert trace.get("review_path") != "independent_extract"
        assert not plan["memory_refs"] and plan["provider"].startswith("fallback:")
        assert "綠茶" not in plan["speech_before"]


def test_hypothetical_conflict_is_not_a_player_memory_in_either_prompt():
    from yining_agent.acting import card
    from yining_agent.story import ACTIVE

    book = ACTIVE.get()[0]
    assert book.finals["conflict"]

    class Capture:
        loopback, output, key = True, "json_schema", ""

        async def _local_response(self, canon, data):
            return canon

    actor = card()
    fallback = asyncio.run(ChatProvider.respond(Capture(), {}))
    for packet, field in [(actor, "author"), (fallback, "author_notes")]:
        assert "conflict" not in packet[field]
        assert book.finals["conflict"][:60] not in json.dumps(packet, ensure_ascii=False)
        assert packet[field]["repair"] and book.finals["repair"].startswith(packet[field]["repair"])
    assert actor["limits"]


@pytest.mark.parametrize("index", [0, 1])
def test_object_update_keeps_the_name_after_a_comma(tmp_path, index):
    model = Direct()
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        ask(client, model, "我的風箏叫橘子。", reading(facts=[[0, "我", "", "風箏", "add"]]))
        text = "我給風箏換了個名字，現在改叫流星。"
        _, tr = ask(client, model, text, reading(facts=[[index, "我", "", "風箏", "update"]]))
        assert tr["operation"] == "UPDATE" and tr["review_path"] == "judge"
        assert any(r["value"] == text[:-1] for r in records(client))


@pytest.mark.parametrize("suffix", ["她改叫流星", "我朋友的改叫流星", "現在改叫流星嗎？", "現在想改叫流星"])
def test_unrelated_or_uncertain_second_clause_stays_out_of_claim(suffix):
    from yining_agent.attribution import Claim, source_parts
    claim = Claim(index=0, owner="我", preference="", topic="風箏", operation="update")
    assert source_parts("我給風箏換了個名字，" + suffix, [claim])[0] == "我給風箏換了個名字"


@pytest.mark.parametrize("mistake", ["missing", "misplaced", "unattested"])
def test_rename_does_not_lose_a_literal_across_reader_and_binder(tmp_path, mistake):
    model = Direct()
    with TestClient(create_app(tmp_path / "p.db", provider=model)) as client:
        ask(client, model, "我的風箏叫橘子。", reading(facts=[[0, "我", "", "風箏", "add"]]))
        model.checked.clear()
        text = "我給風箏換了個名字，現在改叫流星。"
        facts = [[0, "我", "流星", "風箏", "update"]] if mistake == "misplaced" else []
        if not facts:
            name = "其他" if mistake == "unattested" else "流星"
            model.approvals = [json.dumps(dict(owner="我", object="風箏", value=name, operation="update")), "ok"]
        _, tr = ask(client, model, text, reading(facts=facts))
        assert bool(tr.get("subject_rebound")) == (mistake == "missing")
        assert len(model.checked) == (1 if facts else 2)
        assert (tr["operation"] == "UPDATE") == (mistake != "unattested")
        assert any(r["value"] == text[:-1] for r in records(client)) == (mistake != "unattested")
