"""Exercise the actual local guards and one offline review vote per candidate."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from yining_agent import grounded, grounded_review as guard, perspective


@pytest.fixture(autouse=True)
def continuity(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")


def item(value, **changes):
    return dict(subject="我", attribute="休息时的习惯", value=value, valid_for=["current"]) | changes


def prepare(question, speech, evidence, *, refs=("e0",), kind="memory", ambiguous=False):
    line = grounded.Utterance(face="neutral", kind=kind, refs=list(refs), speech=speech)
    book = SimpleNamespace(evidence=evidence, ambiguous=lambda *_: ambiguous,
                           handles={key: SimpleNamespace(id="stored_" + key) for key in evidence})
    req = SimpleNamespace(input=SimpleNamespace(text=question))
    candidate = guard.prepare(line, evidence, book, req)
    actor = dict.fromkeys(("day", "relationship", "recent", "character", "profile", "state", "senses", "roles"))
    actor.update(player=question, continuity={"attention": {"life": list(evidence)}},
                 memory=perspective.views(evidence))
    return actor, candidate, req, book


def review(monkeypatch, args, vote):
    calls, trace = [], {}

    async def judge(_, prompt, view, budget, *, schema, trace):
        calls.append((schema, view, prompt))
        return json.dumps(vote)

    monkeypatch.setattr(guard, "request", judge)
    result = asyncio.run(guard.review(None, *args, trace))
    assert len(calls) == 1
    return result, calls[0], trace


@pytest.mark.parametrize("verb,noun", [("讀", "短篇集"), ("觀察", "候鳥"), ("練", "水彩暈染")])
def test_the_question_can_supply_a_predicate_but_never_a_missing_detail(monkeypatch, verb, noun):
    text = noun + "。我也有點想試。"
    evidence = {"e0": item(verb + noun)}
    args = prepare(f"我休息時常{verb}什麼？", text, evidence)
    result, (schema, view, _), trace = review(monkeypatch, args, dict(
        verdict="ok", basis="cited", owners=["玩家本人"], supplied_by_question=True, qualifiers_intact=True))
    assert schema is guard.ContextualReview and view["mentions"] == [noun]
    assert view["joins"] == [dict(ref="e0", supplied=verb, spoken=noun)]
    assert view["evidence"]["e0"]["value"] == evidence["e0"]["value"] == verb + noun
    assert trace["contextual_verified"] and result[0] == "ok"
    plan, rows = result[1]
    assert [row.id for row in rows] == plan.memory_refs == ["stored_e0"]
    assert plan.speech_before == text and not plan.actions


@pytest.mark.parametrize("vote", [
    dict(qualifiers_intact=False), dict(supplied_by_question=False), dict(owners=["玩家的姐姐"]),
    dict(owners=[]), dict(basis="present"), dict(verdict="unsupported"), dict(verdict="first_only"),
])
def test_no_release_without_every_part_of_the_vote(monkeypatch, vote):
    args = prepare("下课后我常练什么？", "小提琴。", {"e0": item("练小提琴")})
    response = dict(verdict="ok", basis="cited", owners=["玩家本人"],
                    supplied_by_question=True, qualifiers_intact=True) | vote
    result, _, _ = review(monkeypatch, args, response)
    assert result[1] is None


@pytest.mark.parametrize("question,answer", [
    ("我下课后常做什么？", "素描。"),
    ("我下课后常练什么？", "素描。"),
    ("我下课后常练什么？", "人物。"),
    ("我下课后常练什么？", "练素描。"),
    ("我下课后常练什么？", "人物素描。人物素描。"),
    ("我下课后常练什么？", "你弟弟练人物素描。"),
])
def test_no_interior_match_generalization_repetition_or_owner_swap(question, answer):
    with pytest.raises(ValueError):
        prepare(question, answer, {"e0": item("练人物素描")})


def test_qualifier_and_identity_conflicts_still_fail_locally():
    question, answer = "我睡前读什么？", "短篇集。"
    row = item("读短篇集")
    for records in ({"e0": dict(row, valid_for=["former"])}, {"e0": dict(row, status="superseded")},
                    {"e0": row, "e1": item("翻译短篇集", subject="我姐姐")}):
        with pytest.raises(ValueError):
            prepare(question, answer, records)
    with pytest.raises(ValueError, match="wrong_owner"):
        prepare(question, answer, {"e0": row}, ambiguous=True)
    with pytest.raises(ValueError, match="unsupported"):
        prepare(question, answer, {"e0": row}, refs=("e0", "e0"))


def test_two_people_require_alignment_in_spoken_order(monkeypatch):
    evidence = {"e0": item("读短篇集"), "e1": item("画风景画", subject="我同学")}
    query = "我平常读什么，我同学画什么？"
    args = prepare(query, "你讀的是短篇集，同學畫的是風景畫。", evidence, refs=("e1", "e0"))
    vote = dict(verdict="ok", basis="cited", owners=["玩家本人", "玩家的同学"],
                supplied_by_question=True, qualifiers_intact=True)
    result, (_, view, _), _ = review(monkeypatch, args, vote)
    assert view["mentions"] == ["短篇集", "风景画"] and result[0] == "ok"
    wrong_order, _, _ = review(monkeypatch, args, dict(vote, owners=vote["owners"][::-1]))
    assert wrong_order == ("wrong_owner", None)
    with pytest.raises(ValueError, match="wrong_owner"):
        prepare(query, "你畫的是風景畫，同學讀的是短篇集。", evidence, refs=("e0", "e1"))


def test_full_recall_and_attitude_share_one_review_and_one_veto(monkeypatch):
    text = "黃昏。我今天想早一點走。"
    args = prepare("我平常什么时候出门？今天你想几点走？", text, {"e0": item("黄昏")})
    for verdict in ("cited", "unsupported"):
        result, (_, view, _), _ = review(monkeypatch, args, dict(verdict=verdict))
        assert view["speech"] == text and "first" not in view
        if verdict == "cited":
            assert result[1][0].speech_before == text
        else:
            assert result[1] is None
    for verdict in ("first_only", "present"):
        with pytest.raises(ValueError):
            review(monkeypatch, args, dict(verdict=verdict))


def test_statement_is_attributed_testimony_and_never_an_action_receipt(monkeypatch):
    record = dict(event="statement", status="observed", source="也许我下周会搬家。")
    with pytest.raises(ValueError, match="unsupported"):
        prepare("我说过什么？", "你說也許要搬家。", {"e0": dict(record, source="")})
    args = prepare("我说过什么？", "你說也許要搬家。", {"e0": record})
    result, (_, view, prompt), _ = review(monkeypatch, args, dict(verdict="cited"))
    assert "event=statement" in prompt and view["evidence"]["e0"]["玩家原話"] == record["source"]
    assert result[1][0].actions == []
    assertion = prepare("我说过什么？", "我們搬完家了。", {"e0": record})
    rejected, _, _ = review(monkeypatch, assertion, dict(verdict="unsupported"))
    assert rejected == ("unsupported", None)


def test_spontaneous_wish_does_not_need_to_recite_available_facts(monkeypatch):
    args = prepare("有点累。", "我想再陪你一會。", {"e0": item("木雕")}, refs=[], kind="now")
    result, (schema, view, _), _ = review(monkeypatch, args, dict(verdict="present"))
    assert schema is guard.PresentReview and view["continuity"] == args[0]["continuity"]
    assert view["available"] and not view["evidence"] and not result[1][0].memory_refs


def test_original_mode_keeps_literal_policy_and_early_cut(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "grounded")
    memory = {"e0": item("写散文")}
    with pytest.raises(ValueError, match="missing"):
        prepare("我平时写什么？", "散文。", memory)
    _, (_, proposal, _), _, _ = prepare("我平时做什么？", "你写散文。我想读一篇。", memory)
    assert proposal.speech_before == "你写散文。"


def test_verified_short_answer_and_wish_survive_a_restart(tmp_path, monkeypatch):
    """Mock only the provider. Use the service, SQLite and normal delivery receipts."""
    from test_episodes import app, ask, command
    from test_grounded import turn

    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")
    path = tmp_path / "visits.db"
    fact = dict(subject="我", attribute="休息时的习惯", value="做木雕", quote="u0", antecedent="",
                operation="add", kind="property")
    reply = "木雕。我想看看你怎麼下刀。"

    def configure(model, line, facts):
        model.live_format = "json_schema"

        async def generate(job):
            assert job["response_format"]["json_schema"]["name"] == "ContinuousTurn"
            yield json.dumps({"line": dict(line["line"], interest="curious")}, ensure_ascii=False)

        async def vote(job):
            responses = dict(PersonalRecords=dict(facts=facts), Observations=dict(affect=None),
                             PresentReview=dict(verdict="present"),
                             ContextualReview=dict(verdict="ok", basis="cited", owners=["玩家本人"],
                                                   supplied_by_question=True, qualifiers_intact=True))
            return json.dumps(responses[job["response_format"]["json_schema"]["name"]])

        model.events, model._complete = generate, vote

    with app(path) as (client, model):
        configure(model, turn("那我想坐在你旁邊。"), [fact])
        first, _, _ = ask(client, model, "我休息时常做木雕。", receipt=True)
        assert first["input_receipt"]["written"] == 1
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        configure(model, turn(reply, kind="memory", refs=["e0"]), [])
        trace, frames, _ = ask(client, model, "我休息時常做什麼？", day=2, receipt=True)
        assert trace["contextual_verified"] and not trace["repairs"]
        assert frames[-1]["speech_before"] == reply
        assert frames[-1]["memory_refs"] == [first["interest"]["anchor"]]
