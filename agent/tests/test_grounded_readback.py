"""Cross-boundary tests for the personal reader, correction and speech review."""
import asyncio
import json

import pytest

from test_episodes import app, ask, command
from test_grounded import FACT, TEXT, script, turn
from yining_agent import grounded, grounded_records
from yining_agent.grounded_speech import property_readback


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "grounded")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")


def line(text, **changes):
    return grounded.Line(**turn(text, kind="memory", refs=["e0", "e1"])["line"] | changes)


def properties():
    return dict(e0=dict(subject="我", attribute="生日月", value="三月"),
                e1=dict(subject="我妹妹", attribute="生日月", value="八月"))


def test_speech_retains_original_wording_and_stops_after_complete_property_answer():
    draft = line("你是三月，妹妹是八月。你們去年一起去了海邊。")
    kept = property_readback(draft, properties())
    assert kept.speech == "你是三月，妹妹是八月。"
    assert kept.refs == draft.refs
    assert draft.speech != kept.speech


@pytest.mark.parametrize("reply", ["你是八月，你妹妹是三月。", "三月，八月。", "你妹妹三月，你妹妹八月。"])
def test_multiple_people_cannot_exchange_values_or_omit_owners(reply):
    with pytest.raises(ValueError, match="wrong_owner"):
        property_readback(line(reply), properties())


def test_can_answer_with_two_sentences_without_detaching_second_value():
    reply = "是啊，你三月過生日！你妹妹是八月。"
    assert property_readback(line(reply), properties()).speech == reply


def test_relationship_and_scene_are_not_reduced_to_property_answers():
    reply = line("我其實還在想這件事。那時我有一點失望。", refs=["e0"])
    assert property_readback(reply, {"e0": dict(event="disclosure")}) == reply
    unknown = reply.model_copy(update={"refs": ["e8"]})
    assert property_readback(unknown, properties()) == unknown


@pytest.mark.parametrize("label", ["   ", "item_key", "domain", "55", "GENERAL"])
def test_wire_categories_are_not_property_names(label):
    data = dict(subject="我", value="油畫", operation="add", previous="", attribute=label,
                quote="u0", antecedent="", kind="property")
    assert grounded_records.candidate(data) is None
    assert grounded_records.candidate(dict(data, attribute="繪畫媒介"))["domain"] == "attribute"


def test_personal_reader_cannot_overwrite_via_an_unknown_operation():
    data = dict(subject="我", value="油畫", operation="add", previous="e1", attribute="繪畫媒介",
                quote="u0", antecedent="", kind="property")
    assert grounded_records.candidate(data) is None
    assert grounded_records.candidate(dict(data, operation="correct", previous="")) is None
    assert grounded_records.candidate(dict(data, operation="correct", attribute=""))["previous"] == "e1"


def test_correcting_a_value_does_not_require_regenerating_a_field_name(tmp_path):
    db = tmp_path / "history.db"
    with app(db) as (client, model):
        script(model, [turn("有空彈給我聽好不好？", facts=[FACT])], ["ok"])
        ask(client, model, TEXT)
        command(client, 1, "end")
    with app(db, day=2) as (client, model):
        changed = dict(FACT, quote="u1", operation="correct", previous="e0", attribute="", value="長笛")
        script(model, [turn("那我想聽長笛。", facts=[changed])], ["ok"])
        complete = model._complete

        async def vote(job):
            if job["response_format"]["json_schema"]["name"] == "RevisionCheck":
                packet = json.loads(job["messages"][-1]["content"])
                assert packet["changes"][0]["old"]["value"] == "手風琴"
                return json.dumps({"supported": [True]})
            return await complete(job)

        model._complete = vote
        trace, _, _ = ask(client, model, "前面說錯了，我的專長其實是長笛。", day=2)
        assert trace["input_receipt"]["written"] == 1
        command(client, 2, "end")
    with app(db, day=3) as (client, model):
        logs = script(model, [turn("是長笛呀。", kind="memory", refs=["e0"])], ["ok"])
        trace, frames, _ = ask(client, model, "我的專長是什麼？", day=3)
        assert not trace["error"]
        latest = dict(logs)["Turn"]["memory"]["e0"]
        assert latest["attribute"] == FACT["attribute"] and latest["value"] == "長笛"
        assert frames[-1]["memory_refs"] == trace["retrieved"]


def test_independent_personal_read_failure_preserves_the_approved_reply():
    with app() as (client, model):
        script(model, [turn("好想聽聽。")], ["ok"])
        complete = model._complete

        async def incomplete(job):
            if job["response_format"]["json_schema"]["name"] == "PersonalRecords":
                return '{"facts":[],"facts":[]}'
            return await complete(job)

        model._complete = incomplete
        trace, frames, _ = ask(client, model, TEXT)
        assert trace["facts_unavailable"] and trace["incomplete_input"]
        assert frames[-1]["speech_before"] == "好想聽聽。"


@pytest.mark.parametrize("kind,value,expected", [
    ("music", "铜管乐", "音樂偏好"), ("book", "游记", "閱讀偏好"), ("drink", "酸梅汤", "飲品偏好"),
])
def test_preference_type_and_literal_are_distinct(kind, value, expected):
    row = dict(subject="我室友", value=value, operation="add", previous="", attribute="property",
               quote="u0", antecedent="", kind=kind)
    item = grounded_records.candidate(row)
    assert (item["attribute"], item["domain"], item["value"]) == (expected, kind, value)


@pytest.mark.parametrize("player,expected", [
    ("我室友也爱听歌，她偏爱铜管乐。", "u0"),
    ("我室友跟小夏爱听歌，她偏爱铜管乐。", ""),
    ("我室友也爱听歌。她偏爱铜管乐。", ""),
    ("我室友也爱听歌，她们偏爱铜管乐。", ""),
    ("我室友也爱听歌，你偏爱铜管乐。", ""),
])
def test_pointer_repair_requires_a_supplied_owner_and_a_singular_continuation(player, expected):
    row = dict(subject="我室友", value="铜管乐", operation="add", previous="", attribute="",
               quote="u1", antecedent="", kind="music")
    packet = dict(player=player, units=grounded.source_units(player))
    assert grounded_records.candidate(row, packet)["antecedent"] == expected
    assert grounded_records.candidate(dict(row, subject="我同学"), packet)["antecedent"] == ""


def test_first_sentence_needs_separate_approval_and_cannot_leak_an_anecdote():
    with app() as (client, model):
        logs = script(model, [turn("好啊。上周你摔了一跤。")], ["first_only"])
        trace, frames, _ = ask(client, model, "一起散步吗？")
        assert trace["approved_first_only"] and not trace["repairs"]
        assert dict(logs)["Review"]["first"] == frames[-1]["speech_before"] == "好啊。"


def test_actor_alone_cannot_send_a_conversation_to_the_action_planner():
    with app() as (client, model):
        script(model, [turn("", kind="scene"), turn("我也想去耶。")], ["ok"])
        complete = model._complete

        async def route(job):
            if job["response_format"]["json_schema"]["name"] == "SceneRequest":
                return '{"in_room":false}'
            return await complete(job)

        model._complete = route
        trace, frames, _ = ask(client, model, "找天去海边好吗？")
        assert trace["scene_requested"] is False and trace["review_path"] == "grounded"
        assert frames[-1]["speech_before"] == "我也想去耶。"


def test_replacement_and_review_keep_history_but_observers_see_only_player():
    with app() as (client, model):
        script(model, [turn("可以。")], ["ok"])
        ask(client, model, "陪我到阳台坐坐？")
        logs = script(model, [turn("我還有別的事。"), turn("想多陪你一會。")], ["unsupported", "ok"])
        trace, _, _ = ask(client, model, "那现在呢？")
        rows = dict(logs)
        assert trace["repairs"] == 1 and rows["Turn"]["recent"]
        assert rows["Review"]["recent"] == rows["Line"]["recent"] == rows["Turn"]["recent"]
        assert "rejected_speech" not in rows["Line"]
        assert rows["PersonalRecords"]["recent_player"] == ["陪我到阳台坐坐？"]
        assert rows["Observations"]["recent_player"] == rows["PersonalRecords"]["recent_player"]


@pytest.mark.parametrize("owner,allowed", [("我表弟", True), ("我", False), ("小杰", False), ("", False)])
def test_independent_owner_must_be_a_literal_in_the_selected_antecedent(monkeypatch, owner, allowed):
    packet = dict(player="我表弟在厨房，他喜欢酸梅汤。", units={"u0": "我表弟在厨房", "u1": "他喜欢酸梅汤"})
    fact = dict(quote="u1", subject="他", antecedent="u0", domain="drink",
                attribute="飲品偏好", operation="add", previous="", value="酸梅汤")

    async def check(*args, **kwargs):
        return json.dumps({"owners": [owner]})

    monkeypatch.setattr(grounded_records, "request", check)
    [result] = asyncio.run(grounded_records.resolve_people(None, packet, [fact], {}))
    assert result["subject"] == (owner if allowed else "他")
