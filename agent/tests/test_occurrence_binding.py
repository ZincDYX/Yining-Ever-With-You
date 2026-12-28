"""Independent event-level audit against real storage and reopening, offline."""
import json

import pytest

from test_episodes import app, ask, command
from test_lived_experience import notes, report
from yining_agent import adjudication, episodes, reading_recovery
from yining_agent.memory.continuations import REPORT_SCOPE
from yining_agent.memory.facts import Claim


def observe(model, vote, *, reverse=False):
    pair = [["u1", "u2", "我"]]
    model.source_vote = dict(owner="unclear", presentation="unspecified", disclosures=[1, 2],
                             continuations=pair)
    lead, tail = ("1", "0") if reverse else ("0", "1")
    report(model, subjects={"0": "我", "1": "我"}, citations={lead: "u1", tail: "u2"},
           direct=[0, 1], continuations=pair)
    original = model._complete
    calls = []

    async def complete(job):
        system = job["messages"][0]["content"]
        assert not system.endswith(reading_recovery.FACTS_ONLY)
        if system != episodes.BOUNDARY + adjudication.FACT_BINDINGS + REPORT_SCOPE:
            return await original(job)
        packet = json.loads(job["messages"][-1]["content"])
        assert set(packet) == {"player", "source_units", "properties"}
        assert all(set(value) == {"domain", "value"} for value in packet["properties"].values())
        assert "rows" not in system
        calls.append(packet)
        return json.dumps(vote)

    model._complete = complete
    return calls


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("channel,lead,topic,detail,result", [
    ("text", "昨晚我在暗房學沖印", "沖印", "洗出了兩張夜景", "兩張夜景"),
    ("asr", "星期三我去上木工课", "木工课", "刨了一把长柄木勺", "长柄木勺"),
])
def test_consistent_event_scope_preserves_both_clauses_on_reopen(
        tmp_path, reverse, channel, lead, topic, detail, result):
    path = tmp_path / "event.sqlite"
    occurrence = lead + "，" + detail
    facts = [Claim("我", "活動", topic, "add", "", "experience"),
             Claim("我", "結果", result, "add", "", "experience")]
    with app(path) as (client, model):
        calls = observe(model, dict(approved=[0, 1], lead=1, detail=2, same_player=True), reverse=reverse)
        trace, _, _ = ask(client, model, "说起来，" + occurrence + "。", source=channel,
                          facts=facts[::-1] if reverse else facts)
        assert len(calls) == 1 and trace["report_binding"] == "confirmed"
        assert sorted(trace["claims"]) == ["confirmed", "merged"] and not trace.get("coverage_retry")
        row, = notes(client)
        assert row["value"] == topic and row["content"] == occurrence
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        ask(client, model, "我上次说做了什么？", day=2, who="question")
        for packet in (model.packet, model.actor_input):
            item = next(v for v in packet["evidence"].values() if v.get("experience"))
            assert item["day"] == 1 and item["source"] == occurrence


@pytest.mark.parametrize("change", [
    {"approved": [0]}, {"approved": [1, 1]}, {"detail": None},
    {"lead": 0}, {"same_player": False},
    {"rows": []}, {"rows": [[0, "我", 1, 1, True], [1, "我", 2, 2, True]]},
])
def test_abstention_conflict_or_mixed_protocol_never_upgrades_the_detail(change):
    with app() as (client, model):
        vote = dict(approved=[0, 1], lead=1, detail=2, same_player=True)
        vote.update(change)
        calls = observe(model, vote)
        trace, _, _ = ask(client, model, "对了，我昨天上了急救课，练了包扎。", facts=[
            Claim("我", "活动", "急救课", "add", "", "experience"),
            Claim("我", "内容", "包扎", "add", "", "experience")])
        assert len(calls) == 1 and trace["report_binding"] == "rejected"
        assert trace["coverage_failure"] == "report_unconfirmed" and not trace.get("coverage_retry")
        row, = notes(client)
        assert row["content"] == "我昨天上了急救课"


def test_whole_event_vote_cannot_override_a_primary_rejection():
    with app() as (client, model):
        observe(model, dict(approved=[0, 1], lead="u1", detail="u2", same_player=True))
        model.secondary["approved"] = [0]
        trace, _, _ = ask(client, model, "说起来，我去听了公开课，学了五线谱。", facts=[
            Claim("我", "课外", "公开课", "add", "", "experience"),
            Claim("我", "笔记", "五线谱", "add", "", "experience")])
        assert trace["report_binding"] == "rejected" and not trace.get("coverage_retry")
        row, = notes(client)
        assert row["content"] == "我去听了公开课"


@pytest.mark.parametrize("span,valid", [
    (["u1", "u2"], True), ("u1, u2", True), ([1, 2], True),
    (["u2", "u1"], False), ("u0,u1", False), ("u1,u1", False), ([True, 2], False)])
def test_multi_unit_citation_needs_the_exact_independently_confirmed_span(span, valid):
    with app() as (client, model):
        observe(model, dict(approved=[0, 1], lead="u1", detail="u2", same_player=True))
        model.secondary = dict(subjects={"0": "我"}, direct=[0], citations={"0": span})
        event = "我参加了社区实习，修好了旧收音机"
        trace, _, _ = ask(client, model, "昨天，" + event + "。", facts=[
            Claim("我", "经历", "旧收音机", "add", "", "experience")])
        assert (trace.get("report_binding") == "confirmed") == valid
        assert any(item["content"] == event for item in notes(client)) == valid


@pytest.mark.parametrize("primary,blind", [(True, True), (False, True), (True, False)])
def test_source_can_locate_two_units_but_cannot_decide_their_shared_subject(primary, blind):
    with app() as (client, model):
        observe(model, dict(approved=[0, 1], lead="u1", detail="u2", same_player=blind))
        model.source_vote["continuations"] = []
        if not primary:
            model.secondary.pop("continuations")
        event = "我去参加了写生课，画了三棵树"
        trace, _, _ = ask(client, model, "前天，" + event + "。", facts=[
            Claim("我", "活动", "写生课", "add", "", "experience"),
            Claim("我", "画面", "三棵树", "add", "", "attribute")])
        row, = notes(client)
        assert (trace["report_binding"] == "confirmed") == (primary and blind)
        assert (row["content"] == event) == (primary and blind)
