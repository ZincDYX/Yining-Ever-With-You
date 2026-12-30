"""Scope review never supplies a new value or a person absent from the source."""
import asyncio
from types import SimpleNamespace

import pytest

from yining_agent import grounded_scope as scope
from yining_agent.grounded_facts import Fact, fact_results


@pytest.mark.parametrize("owner,topic,detail,value", [
    ("我", "学了篆刻", "尤其爱刻闲章", "闲章"),
    ("我同桌", "很爱看剧", "最喜欢看歌剧", "歌剧"),
    ("小夏", "在学法语", "常听广播剧", "广播剧"),
])
@pytest.mark.parametrize("status", ["approve", "different", "timeout", "veto"])
def test_distinct_detail_proved_without_changing_the_general_fact(monkeypatch, owner, topic, detail, value, status):
    head = owner + topic
    text = head + "，" + detail + "。"
    words = SimpleNamespace(text=text, source="text", confidence=None)
    facts = [Fact(subject=owner, quote=head, attribute="活动", value=topic[-2:]),
             Fact(subject=owner, quote=detail, attribute="活动类型", value=value)]
    calls = []

    async def judge(model, prompt, view, *args, **kwargs):
        calls.append(view)
        result = []
        for item in view["claims"]:
            assert "subject" not in item
            if item["index"] == 1:
                assert item["antecedent"] == head and item["quote"] == detail
            if status == "timeout":
                raise asyncio.TimeoutError
            actual = "其他人" if item["index"] and status == "different" else owner
            result.append(scope.Holder(index=item["index"], owner=actual, single_person=True,
                                       independent_assertion=not item["index"] or status != "veto"))
        return scope.Holders(readings=result).model_dump_json()

    monkeypatch.setattr(scope, "request", judge)
    trace = {}
    rows, grants = asyncio.run(scope.attest(None, text, [f.model_dump() for f in facts], trace, accounts=True))
    assert trace.get("rejected_units", []) == (["u1"] if status in ("veto", "different") else [])
    assert len(calls) == 1
    resolved = [Fact(**r) if r else None for r in rows]
    first, second = fact_results(SimpleNamespace(input=words), resolved, None, True, grants=grants)
    if status != "timeout" or owner == "我":
        assert first and first.subject == owner
    assert bool(second) == (status == "approve")
    if second:
        assert second.literal == value and second.subject == owner
        wrong = resolved[1].model_copy(update={"attribute": "地址"})
        assert fact_results(SimpleNamespace(input=words), [wrong], None, True, grants=grants) == (None,)


@pytest.mark.parametrize("head,stop,tail", [
    ("我在练琴", "。", "最喜欢吹陶笛"),
    ("我在练琴", "，", "她最喜欢吹陶笛"),
    ("我和小吴在练琴", "，", "最喜欢吹陶笛"),
    ("我弟弟在练琴", "，", "最喜欢吹陶笛"),
    ("我在练琴", "，", "最喜欢吹陶笛吗"),
    ("我在练琴", "；", "最喜欢吹陶笛"),
])
def test_omitted_person_cannot_jump_between_people_or_sentences(head, stop, tail):
    detail = Fact(subject="我", quote=tail, attribute="乐器", value="陶笛")
    assert not scope.continuation(detail, head + stop + tail)


def read(monkeypatch, text, original, vote, *, quote="我擅长装帧", value="装帧", attribute="特长"):
    proposed = Fact(quote=quote, subject=original, attribute=attribute, value=value)
    words = SimpleNamespace(text=text, source="text", confidence=None)
    req = SimpleNamespace(input=words)
    calls, trace = [], {}

    async def answer(model, prompt, view, *args, **kwargs):
        calls.append(view)
        assert "subject" not in view["claims"][0]
        if vote is None:
            raise asyncio.TimeoutError
        owner, approved = vote
        row = scope.Holder(index=0, owner=owner, single_person=bool(owner), independent_assertion=approved)
        return scope.Holders(readings=[row]).model_dump_json()

    monkeypatch.setattr(scope, "request", answer)
    rows, grants = asyncio.run(scope.attest(None, text, [proposed.model_dump()], trace))
    items = [Fact(**f) if f else None for f in rows]
    return fact_results(req, items, None, True, grants=grants)[0], calls


@pytest.mark.parametrize("text,vote,ok", [
    ("我擅长装帧，意外吧？", ("我", True), True),
    ("我擅长装帧，还有比这个更好的兼职吗？", ("我", True), True),
    ("我擅长装帧，如果明年有空想学木工。", ("我", True), True),
    ("我擅长装帧，如果这句话成立就好了。", ("我", False), False),
    ("我擅长装帧，真的吗？", ("我", False), False),
    ("我擅长装帧，有谁信呢？", None, False),
    ("如果我擅长装帧，还有必要报课吗？", ("我", True), False),
    ("我擅长装帧？", ("我", True), False),
    ("她说我擅长装帧，奇怪吧？", ("我", True), False),
])
def test_scope_vote_cannot_trim_the_prefix_or_license_a_direct_question(monkeypatch, text, vote, ok):
    item, calls = read(monkeypatch, text, "我", vote)
    assert bool(item) is ok
    assert len(calls) <= 1


@pytest.mark.parametrize("original,owner,expected", [
    ("我自己的相机", "我", "我"), ("阿茶的相机", "阿茶", "阿茶"),
    ("我自己的相机", "我自己的相机", None), ("我朋友", "我", "我朋友"),
    ("我同学的相机", "我", None), ("阿茶的相机", "阿秀", None),
    ("我们俩", "", None), ("张画师", "张", None),
])
def test_agreement_is_limited_to_the_same_person_and_property(monkeypatch, original, owner, expected):
    quote = original + "用的是银灰色外壳"
    result, _ = read(monkeypatch, quote + "。", original, (owner, True),
                     quote=quote, value="银灰色", attribute="相机外壳颜色")
    assert (result.subject if result else None) == expected


def test_proof_only_applies_to_the_exact_approved_claim():
    player = "我收藏银币和邮票，很少见吧？"
    word = SimpleNamespace(text=player, source="text", confidence=None)
    fact = Fact(quote="我收藏银币和邮票", subject="我", attribute="藏品", value="银币")
    changed = fact.model_copy(update={"value": "邮票"})
    assert fact_results(SimpleNamespace(input=word), [changed], None, True,
                        grants={scope.assertion_key(fact)}) == (None,)


def test_normal_statement_does_not_add_a_model_request(monkeypatch):
    item, calls = read(monkeypatch, "我擅长装帧。", "我", None)
    assert item.subject == "我" and not calls
