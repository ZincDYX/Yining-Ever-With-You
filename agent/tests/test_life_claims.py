"""A citation verifies only the statement it covers, including its polarity."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_episodes import app, ask
from test_turn_proposal import plain
from yining_agent import adjudication, episodes, life_history
from yining_agent.turn_proposal import PASSIVE


def check(text, parts, *, premise=False, sources=None):
    review = life_history.ClaimReview.model_validate_json(json.dumps({
        "parts": parts, "unsupported_premise": premise}))
    return review.reason(dict(speech=text, sources=sources or {}, shared_refs=False))


def test_cross_script_assertions_need_full_ordered_coverage_and_individual_evidence():
    originals = {"past": ["我小時候住海邊。"], "album": ["我的相簿是舅舅送的。"]}
    first = ["我小时候住海边", "fact", "past", "小時候住海邊"]
    second = ["相簿是舅舅送的", "fact", "album", "相簿是舅舅送的"]
    speech = "我小時候住海邊。相簿是舅舅送的！"
    assert not check(speech, [first, second], sources=originals)
    assert check(speech, [first], sources=originals) == "life_coverage"
    assert check(speech, [second, first], sources=originals) == "life_coverage"
    combined = [first[0] + second[0], "fact", "past", first[-1]]
    assert check(speech, [combined], sources={"past": originals["past"]}) == "life_coverage"
    assert check(speech, [first, [second[0], "fact", "past", second[-1]]],
                 sources=originals) == "life_source"
    assert check(speech, [first, [second[0], "fact", "past", first[-1]]],
                 sources=originals) == "life_anchor"
    assert check(speech, [first, [second[0], "missing", "", ""]],
                 sources=originals) == "life_unsupported"


@pytest.mark.parametrize("claim,quote,source,reason", [
    ("沒參加合唱團", "參加合唱團", "我以前參加合唱團。", "life_denial"),
    ("没当过队长", "没当过队长", "畢業那年是球隊隊長。", "life_source"),
    ("不曾去过海边", "海边", "我放假喜歡去海邊。", "life_denial"),
    ("这杯没加冰", "這杯沒加冰", "這杯沒加冰。", ""),
])
def test_denial_requires_the_actual_negative_predicate(claim, quote, source, reason):
    assert check(claim, [[claim, "denial", "k", quote]], sources={"k": [source]}) == reason


def test_a_true_clause_cannot_authorize_an_unrelated_clause_even_if_the_judge_drops_the_comma():
    text = "我住在海边，还去山里做过向导。"
    pair = ["我住在海边还去山里做过向导", "fact", "bio", "我住在海边"]
    assert check(text, [pair], sources={"bio": ["我住在海边"]}) == "life_anchor"


def test_two_sources_for_one_fact_need_only_one_direct_passage():
    text = "我读的是建筑学。"
    part = ["我读的是建筑学", "fact", "bio", "建筑学"]
    assert not check(text, [part], sources={"bio": ["本科专业为建筑学"], "identity": ["建筑学"]})


def test_authorized_source_sentence_is_resolved_by_code_and_cannot_be_supplied_by_the_model():
    sources = {"identity": ["园艺专业"], "past": ["起初在排练。后来去操场了。"]}
    passages = life_history.passage_index(sources)
    draft = life_history.IndexedDraft(answers=[("操场。", "s2"), ("这件事说不准。", "")])
    result = draft.resolve(passages)
    assert result.answers == [("操场。", "past", "后来去操场了"), ("这件事说不准。", "", "")]
    review = life_history.AuthoredReview(checks=[("操场", "fact"), ("这件事说不准。", "unknown")])
    assert review.approved(["后来去哪", "之前去哪里训练"], result, sources)
    with pytest.raises(ValueError, match="unknown_passage"):
        life_history.IndexedDraft(answers=[("操场。", "s3")]).resolve(passages)


def test_second_indicator_can_route_a_missed_biography_question_but_not_an_unrelated_statement():
    source = SimpleNamespace(question="other")
    critic = SimpleNamespace(life_keys={"past"})
    card = {"author": {"past": "小时候学过古筝。"}}
    read = SimpleNamespace(who="question")
    assert life_history.can_reconstruct(source, read, critic, "life_unsupported", card)
    assert not life_history.can_reconstruct(source, read, critic, "life_unsupported", {})
    read.who = "self"
    assert not life_history.can_reconstruct(source, read, critic, "life_unsupported", card)


def test_uncertainty_does_not_license_an_unsupported_premise_or_memory():
    admission = ["我不太確定耶", "unknown", "", ""]
    assert not check(admission[0], [admission])
    assert check(admission[0], [admission], premise=True) == "life_premise"
    asserted = ["那次搬家的時候", "shared", "", ""]
    assert check(asserted[0] + admission[0], [asserted, admission]) == "life_scope"
    assert check("我不太確定耶，那次搬家的時候", [admission]) == "life_coverage"


@pytest.mark.parametrize("second,kind,ok", [
    (("这件事我不确定。", "", ""), "unknown", True),
    (("我曾经去滑雪。", "past", "学过古筝"), "fact", False),
    (("我没在大学学过古筝。", "past", "学过古筝"), "denial", False),
    (("我不清楚。", "past", "学过古筝"), "unknown", False),
    (("我不清楚。", "", ""), "invalid", False),
])
def test_reconstruction_checks_each_answer_in_order_and_cannot_reuse_an_unrelated_passage(second, kind, ok):
    prompts = ["小时候学的乐器是啥", "当翻译时接过多大的单"]
    first = ("小时候学过古筝。", "past", "小时候学过古筝")
    sources = {"past": ["小时候学过古筝。"]}
    draft = life_history.AuthoredDraft(answers=[first, second])
    verify = life_history.AuthoredReview(checks=[(first[0], "fact"), (second[0], kind)])
    assert verify.approved(prompts, draft, sources) is ok
    assert not verify.approved(prompts + ["还有呢"], draft, sources)
    verify.checks.reverse()
    assert not verify.approved(prompts, draft, sources)


def test_character_identity_is_an_authorized_source_distinct_from_style():
    view = life_history.character(dict(identity=dict(age=21, hometown="臺南"), voice="例句"), critic=True)
    assert "identity" in view["life_keys"]
    assert "voice" not in view["life_keys"]
    assert not life_history.check({"character": view, "以寧草稿": {"speech": "我21歲了。"}}, ["identity"])


@pytest.mark.parametrize("question,keys,timeout,expected", [
    ("other", [], False, ""),
    ("compound", [], False, "life_premise"),
    ("biography", [], False, "life_premise"),
    ("prop", [], True, "life_unverified"),
    ("other", ["past"], False, ""),
    ("biography", ["past"], True, "life_unverified"),
])
def test_second_review_sees_only_cited_authored_material_and_fails_closed(question, keys, timeout, expected):
    sentence = "我參加過合唱團"
    packet = dict(character=dict(author=dict(past=sentence), voice="style", routine="other",
                                 identity={"age": 24}), scene={}, player="說說你的過去")
    line = SimpleNamespace(speech=sentence, refs=[])
    verdict = adjudication.SpeechAudit(personal="history", grounded="present", speech="ok",
                                       life=keys, roles="aligned", answers=[])
    calls = []
    trace = {}

    async def review(judge, prompt, view, schema, metrics, timer):
        calls.append(timer)
        assert prompt == life_history.CLAIM_REVIEW
        assert set(view) == {"speech", "player", "premise", "shared_refs", "sources"}
        assert view["sources"] == ({"past": [sentence]} if keys else {})
        if timeout:
            raise asyncio.TimeoutError
        return schema(parts=[[sentence, "fact", "past", sentence]], unsupported_premise=not keys)

    source = SimpleNamespace(question=question)
    if question == "compound":
        source = SimpleNamespace(question="other", questions=[("memory", "上回呢"), ("setting", "你的過去")])
    result = asyncio.run(life_history.verify(None, review, packet, line, verdict, source, trace))
    assert result == expected
    assert calls == (["life_review_ms"] if keys or question != "other" else [])
    assert sentence not in str(trace)


@pytest.mark.parametrize("deny,parts_issue", [(False, ""), (True, "life_denial")])
def test_runtime_uses_second_review_even_when_the_first_one_is_fooled(deny, parts_issue):
    speech = "我在清華念書。" + ("我從沒去過北京。" if deny else "")
    premise = "你去北京讀書"
    answer = "這個我不太有把握耶。"
    with app() as (client, model):
        model.source_vote = dict(owner="unclear", presentation="unspecified",
                                 question="biography", premise=premise)
        original = model._complete

        async def vote(job):
            policy = job["messages"][0]["content"]
            if policy.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                data = dict(personal="history", roles="aligned", answers=[], grounded="canon",
                            speech="ok", request="none", life=["bio"])
                if policy.endswith(PASSIVE):
                    data.update(passive=True, coherent=True)
                return json.dumps(data)
            if policy.startswith(episodes.BOUNDARY + life_history.CLAIM_REVIEW):
                parts = [["我在清華念書", "fact", "bio", "北京念清華"]]
                if deny:
                    parts.append(["我從沒去過北京", "denial", "bio", "北京"])
                return json.dumps(dict(parts=parts, unsupported_premise=False))
            if policy.startswith(episodes.BOUNDARY + adjudication.ADMISSION):
                return json.dumps(dict(quote=answer, uncertainty_only=True, fact_free=True))
            return await original(job)

        model._complete = vote
        tr, frames, _ = ask(client, model, premise + "之後選了哪所學校？", who="question",
                            update=plain(speech), spoken=answer)
        assert tr["review_attempts"][0]["reason"] == parts_issue
        assert not tr["error"]
        assert frames[-1]["speech_before"] == (answer if deny else speech)
        assert not frames[-1]["memory_refs"] and not frames[-1]["actions"]
