"""Simulated independent model votes, real turn processing and SQLite reopen."""
import json

import pytest

from test_episodes import app, ask, command
from test_lived_experience import notes, report
from yining_agent import adjudication, episodes, reading_recovery
from yining_agent.memory.continuations import REPORT_SCOPE, extend_report
from yining_agent.memory.facts import Claim
from yining_agent.memory.ledger import Assertion


def install_votes(model, facts, rows, *, source="unclear", **changes):
    model.source_vote = dict(owner=source, disclosures=["u1", "u2"], presentation="unspecified")
    report(model, citations={"0": "u2"}, continuations=[[1, 2, "我"]])
    model.secondary.update(changes)
    complete = model._complete
    stages = []

    async def respond(job):
        policy = job["messages"][0]["content"]
        if policy == episodes.PRIVACY:
            assert json.loads(job["messages"][-1]["content"]) == {}
            return json.dumps(dict(speech="這些事就留給自己吧。"))
        if policy.endswith(reading_recovery.FACTS_ONLY):
            stages.append("extract")
            return json.dumps(dict(who="self", confidence=.95, new_facts=facts))
        if policy.startswith(episodes.BOUNDARY + adjudication.FACT_BINDINGS):
            stages.append("bind")
            return json.dumps(dict(rows=rows))
        return await complete(job)

    model._complete = respond
    return stages


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("lead,activity,detail,topic,channel", [
    ("我下午上了烘焙課", "烘焙課", "做了一盤薄荷餅乾", "薄荷餅乾", "asr"),
    ("上周我参加了社团展演", "社团展演", "跳了一支探戈", "跳了一支探戈", "text"),
])
def test_complementary_reviews_survive_reordering_and_restart(
        tmp_path, reverse, lead, activity, detail, topic, channel):
    path = tmp_path / "experience.db"
    quoted = lead + "，" + detail
    original = Claim("我", "活動", topic, "add", "", "experience")
    facts = [original._replace(value=activity), original._replace(attribute="成果")]
    with app(path) as (client, model):
        stages = install_votes(model, facts[::-1] if reverse else facts, [[int(reverse), "我", 1, 1, True]])
        trace, _, _ = ask(client, model, f"最近挺忙的，{quoted}。先不聊了。", facts=[original], source=channel)
        assert stages == ["extract", "bind"]
        assert trace["coverage_recovered"] and not trace.get("coverage_failure")
        assert sorted(trace["claims"]) == ["confirmed", "merged"]
        row, = notes(client)
        assert row["content"] == quoted and row["value"] == activity
        command(client, 1, "end")
    with app(path, 2) as (client, model):
        ask(client, model, "還記得我上回做了什麼？", who="question", recall=True, day=2,
            refs=["e0"], grounded="memory", spoken="你說過" + topic + "。")
        for packet in (model.packet, model.actor_input):
            record = packet["evidence"]["e0"]
            assert record["experience"] and record["day"] == 1
            assert record["topic"] == activity and record["source"] == quoted


@pytest.mark.parametrize("failure", [
    "mixed", "missing_link", "wrong_reference", "undisclosed", "different_person", "name_collision",
    "wrong_domain", "wrong_value", "replaced", "no_head", "conflict", "repeated", "question",
    "stale_owner", "no_consent", "privacy",
])
def test_unmatched_evidence_cannot_gain_authority_from_a_second_read(failure):
    with app(notes=failure != "no_consent") as (client, model):
        original = Claim("我", "練習", "晚安曲", "add", "", "experience")
        facts = [original._replace(value="排練"), original]
        rows = [[0, "我", 1, 1, True]]
        changes = {
            "mixed": dict(source="mixed"),
            "missing_link": dict(continuations=[]),
            "wrong_reference": dict(antecedents={"0": "u0"}),
            "undisclosed": dict(direct=[]),
            "different_person": dict(subjects={"0": "小文"}),
        }
        if failure == "wrong_domain":
            facts[1] = original._replace(domain="attribute")
        if failure == "wrong_value":
            facts[1] = original._replace(value="獨唱")
        if failure == "replaced":
            facts[1] = original._replace(previous="e1")
        if failure == "name_collision":
            facts[1] = original._replace(subject="同事小文")
        if failure == "no_head":
            rows.clear()
        if failure == "conflict":
            rows.append([1, "別人", 2, 1, False])
        if failure == "stale_owner":
            rows.append([1, "我", 2, 0, True])
        install_votes(model, facts, rows, **changes.get(failure, {}))
        extra = {"repeated": "。晚安曲。", "question": "？", "privacy": "。密碼不要外傳。"}.get(failure, "")
        ask(client, model, "聊聊近況，我去排練了，獨唱了晚安曲" + extra, facts=[original])
        assert all("晚安曲" not in row["content"] for row in notes(client))


def test_both_explicit_links_can_supply_the_same_omitted_owner_without_retry():
    with app() as (client, model):
        link = [["u0", "u1", "我"]]
        model.source_vote = dict(owner="player", presentation="unspecified", disclosures=["u0"], continuations=link)
        report(model, citations={"0": "u1"}, continuations=link)
        trace, _, _ = ask(client, model, "我参加了市集，卖出了第一幅画。",
                          facts=[Claim("我", "成果", "第一幅画", "add", "", "experience")])
        assert trace["claims"] == ["confirmed"] and not trace.get("coverage_retry")
        row, = notes(client)
        assert row["content"] == "我参加了市集，卖出了第一幅画"


@pytest.mark.parametrize("rows", [
    [[0, "我", 1, 0, True]], [[0, "我", 1, 1, True]], [[0, "我", 0, 0, True]],
    [[0, "我", 1, 0, False]], [[0, "他", 1, 0, False]], [[0, "我", 1, 0, True]] * 2, [],
])
def test_whole_event_head_citation_needs_precise_independent_topic_location(rows):
    with app() as (client, model):
        link = [["u0", "u1", "我"]]
        model.source_vote = dict(owner="unclear", presentation="unspecified",
                                 disclosures=["u0"], continuations=link)
        report(model, citations={"0": "u0"}, continuations=link)
        original = model._complete

        async def check(job):
            if job["messages"][0]["content"].startswith(episodes.BOUNDARY + adjudication.FACT_BINDINGS):
                return json.dumps({"rows": rows})
            return await original(job)

        model._complete = check
        raw = "上周我去湿地观鸟，遇到了黑天鹅"
        trace, _, _ = ask(client, model, raw + "。", facts=[Claim("我", "见闻", "黑天鵝", "add", "", "experience")])
        approved = rows == [[0, "我", 1, 0, True]]
        assert any(m["content"] == raw for m in notes(client)) == approved
        assert bool(trace.get("coverage_recovered")) == approved


@pytest.mark.parametrize("approval", ["omitted", "agreed", "conflict", "ambiguous"])
def test_only_an_approved_result_can_extend_a_preserved_activity(approval):
    with app() as (client, model):
        original = Claim("我", "週末活動", "划船課", "add", "", "experience")
        detail = original._replace(attribute="里程", value="兩公里")
        rows = [[0, "我", 1, 1, True]]
        if approval != "omitted":
            rows.append([1, "我", 2, 1 if approval == "agreed" else 2, True])
        if approval == "ambiguous":
            rows.append([1, "我", 2, 1, True])
        install_votes(model, [original._replace(attribute="活動種類"), detail], rows, citations={"0": "u1"})
        lead = "我去上了划船課"
        quote = lead + "，划了兩公里"
        trace, _, _ = ask(client, model, "說個好消息，" + quote, facts=[original])
        row, = notes(client)
        assert row["content"] == (quote if approval == "agreed" else lead)
        assert bool(trace.get("coverage_recovered")) == (approval == "agreed")


def test_longer_report_cannot_swallow_another_approval_or_change_identity():
    claim = Assertion("我", "課程", "爵士舞", "add", excerpt="我報名了爵士舞")
    other = Assertion("我", "愛好", "排球", "add")
    extended = Assertion("我", "活動", "爵士舞", "add", excerpt="我報名了爵士舞，學了兩套動作")
    status = ["confirmed", "merged"]
    assert not extend_report([claim, other], [extended], status)
    assert not extend_report([claim], [extended], ["confirmed", "unbound"])
    assert not extend_report([other], [extended], status)
    assert extend_report([claim], [extended], status).attribute == claim.attribute


@pytest.mark.parametrize("case", ["accepted", "empty", "timeout", "conflict", "swapped", "bad_parent", "duplicate"])
@pytest.mark.parametrize("reverse", [False, True])
def test_unresolved_disclosure_pair_uses_blind_vote_without_reextracting(case, reverse):
    with app() as (client, model):
        link = [[1, 2, "我"]]
        model.source_vote = dict(owner="unclear", presentation="unspecified", disclosures=[1, 2], continuations=link)
        head, tail = (1, 0) if reverse else (0, 1)
        report(model, subjects={"0": "我", "1": "我"}, citations={str(head): "u1", str(tail): "u2"},
               direct=[0, 1], continuations=link)
        facts = [Claim("我", "活動", "手作坊", "add", "", "experience"),
                 Claim("我", "成果", "琥珀色的杯墊", "add", "", "experience")]
        complete = model._complete
        calls = []

        async def audit(job):
            policy = job["messages"][0]["content"]
            assert not policy.endswith(reading_recovery.FACTS_ONLY)
            if not policy.startswith(episodes.BOUNDARY + adjudication.FACT_BINDINGS):
                return await complete(job)
            calls.append("bind")
            payload = json.loads(job["messages"][-1]["content"])
            assert set(payload) == {"player", "source_units", "properties"}
            assert all(set(row) == {"value", "domain"} for row in payload["properties"].values())
            if case == "timeout":
                raise TimeoutError()
            first, last = [head, "我", 1, 1, True], [tail, "我", 2, 1, True]
            rows = {"empty": [], "conflict": [first, [tail, "別人", 2, 1, False]],
                    "bad_parent": [first, [tail, "我", 2, 2, True]],
                    "swapped": [[tail, "我", 1, 1, True], [head, "我", 2, 1, True]],
                    "duplicate": [first, first]}.get(case, [last, first])
            return json.dumps(dict(rows=rows))

        model._complete = audit
        lead = "我昨天去了一趟手作坊"
        quote = lead + "，做了琥珀色的杯墊"
        trace, _, _ = ask(client, model, "跟你說，" + quote + "。", facts=facts[::-1] if reverse else facts)
        assert calls == ["bind"] and not trace.get("coverage_retry")
        assert (trace["report_binding"] == "confirmed") == (case == "accepted")
        row, = notes(client)
        assert row["content"] == (quote if case == "accepted" else lead)


@pytest.mark.parametrize("tail", [False, True, "head_reference", "whole"])
@pytest.mark.parametrize("scope", ["confirmed", "missing", "unrelated", "reversed"])
def test_one_extracted_topic_needs_two_independently_bound_units(tail, scope):
    with app() as (client, model):
        link = [["u0", "u1", "我"]]
        model.source_vote = dict(owner="player" if tail == "head_reference" else "unclear",
                                 presentation="unspecified", disclosures=["u0", "u1"],
                                 continuations=link)
        model.secondary = dict(continuations=link, citations={"0": "u1" if tail is True else "u0"},
                               subjects={"0": "我"}, direct=[0])
        prompt = "昨天我参加了合唱团排练，学会了整首夜曲"
        original = model._complete

        async def check(job):
            policy = job["messages"][0]["content"]
            if policy.startswith(episodes.BOUNDARY + adjudication.FACT_BINDINGS):
                first = [0, "我", 0, 0, True]
                second = [1, "我", 1, 0, True]
                if REPORT_SCOPE not in policy:
                    return '{"rows":[]}'
                parts = json.loads(job["messages"][-1]["content"])["properties"]
                assert [item["value"] for item in parts.values()] == prompt.split("，")
                rows = dict(confirmed=[first, second], missing=[second],
                            unrelated=[first, [1, "她", 1, 1, False]],
                            reversed=[[0, "我", 1, 0, True], [1, "我", 0, 0, True]])
                return json.dumps({"rows": rows[scope]})
            if policy.endswith(reading_recovery.FACTS_ONLY):
                return '{"who":"self","confidence":0.97,"new_facts":[]}'
            return await original(job)

        model._complete = check
        topic = prompt if tail == "whole" else ("夜曲" if tail else "合唱团排练")
        trace, _, _ = ask(client, model, prompt + "。", facts=[Claim("我", "活动", topic, "add", "", "experience")])
        assert (trace.get("report_binding") == "confirmed") == (scope == "confirmed")
        assert any(m["content"] == prompt for m in notes(client)) == (scope == "confirmed")
