"""Scope review never supplies a new value or a person absent from the source."""
import asyncio
import json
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


@pytest.mark.parametrize("lead,owner,link", [
    ("每到傍晚我都去河边观鸟", "我", ""),
    ("放假时，在公园我同學常常观鸟", "我同學", "在公园我同學常常观鸟"),
    ("每个周末，阿琪都会去观鸟", "阿琪", ""),
])
def test_fronted_context_still_needs_a_matching_independent_owner(monkeypatch, lead, owner, link):
    quote = "尤其喜欢看翠鸟"
    text = lead + "，" + quote + "。"
    item = Fact(quote=quote, subject=owner, attribute="喜爱的鸟类", value="翠鸟", antecedent=link)
    req = SimpleNamespace(input=SimpleNamespace(text=text, source="text", confidence=None))
    assert fact_results(req, [item], None, True) == (None,)

    async def review(model, prompt, view, *args, **kwargs):
        claim, = view["claims"]
        assert "subject" not in claim and claim["antecedent"] == lead.split("，")[-1]
        vote = scope.Holder(index=0, owner=owner.replace("學", "学"), single_person=True,
                            independent_assertion=True)
        return scope.Holders(readings=[vote]).model_dump_json()

    monkeypatch.setattr(scope, "request", review)
    rows, grants = asyncio.run(scope.attest(None, text, [item.model_dump()], {}, accounts=True))
    checked = [Fact(**row) for row in rows]
    result, = fact_results(req, checked, None, True, grants=grants)
    assert (result.subject, result.literal) == (owner, "翠鸟")
    assert fact_results(req, checked, None, False, grants=grants) == (None,)


@pytest.mark.parametrize("lead", [
    "昨天我姐姐在练习", "昨天我与朋友在练习", "昨天小安和我在练习", "小安昨天问我",
    "我同桌说，周一我在练习", "如果周一我在练习", "周一我在练习，她也来了",
    "周一我在练习，周二我也练习", "他说过：周一我在练习", "周一我在练习；后来休息",
])
def test_background_or_object_is_not_a_license_to_pick_a_person(lead):
    detail = Fact(quote="最爱唱民谣", subject="我", attribute="曲风", value="民谣")
    assert not scope.continuation(detail, lead + "，" + detail.quote)


def test_report_with_a_valid_explicit_link_still_requires_approval_of_the_whole_account(monkeypatch):
    lead, detail = "旅行时我赶错了车", "坐到了外地"
    text = lead + "，" + detail + "。"
    event = Fact(domain="experience", subject="我", attribute="乘车经历", quote=detail,
                 value="坐到了外地", antecedent=lead)
    req = SimpleNamespace(input=SimpleNamespace(text=text, source="text", confidence=None))
    assert not scope.personal_account(event.model_copy(update={"antecedent": "我赶错了车"}), text)
    assert fact_results(req, [event], None, True) == (None,)

    async def review(model, prompt, view, *args, **kwargs):
        assert prompt == scope.ACCOUNT and view["claims"][0]["quote"] == text
        vote = scope.Holder(index=0, owner="我", single_person=True, independent_assertion=True)
        return scope.Holders(readings=[vote]).model_dump_json()

    monkeypatch.setattr(scope, "request", review)
    rows, grants = asyncio.run(scope.attest(None, text, [event.model_dump()], {}, accounts=True))
    verified = Fact(**rows[0])
    assert fact_results(req, [verified], None, True) == (None,)
    result, = fact_results(req, [verified], None, True, grants=grants)
    assert result.excerpt == text


def test_habit_and_subjectless_detail_survive_restart_as_distinct_properties(monkeypatch, tmp_path):
    from test_episodes import app, ask, command, memories
    from test_grounded import turn

    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")
    db = tmp_path / "visit.db"
    common = dict(subject="我", kind="property", operation="add")
    facts = [dict(common, quote="u0", antecedent="", attribute="清晨活动", value="晨跑"),
             dict(common, quote="u1", antecedent="u0", attribute="晨跑偏好路线", value="湖边小路")]

    async def generate(job):
        assert job["response_format"]["json_schema"]["name"] == "ContinuousTurn"
        yield json.dumps({"line": turn("那我得把鬧鐘調早點。")["line"]})

    async def vote(job):
        responses = dict(PersonalRecords=dict(facts=facts), Observations=dict(affect=None),
                         PresentReview=dict(verdict="present"),
                         Holders=dict(readings=[dict(index=1, owner="我", single_person=True,
                                                     independent_assertion=True)]))
        return json.dumps(responses[job["response_format"]["json_schema"]["name"]])

    with app(db) as (client, model):
        model.live_format, model.events, model._complete = "json_schema", generate, vote
        trace, _, _ = ask(client, model, "每天清晨我都去晨跑，最喜欢走湖边小路。", receipt=True)
        assert trace["claims"] == ["confirmed", "confirmed"]
        assert trace["input_receipt"]["written"] == 2
        command(client, 1, "end")
    with app(db, day=2) as (client, _):
        notes = [m for m in memories(client) if m["kind"] == "note"]
        assert {(m["binding"]["subject"], m["binding"]["literal"]) for m in notes} == {
            ("我", "晨跑"), ("我", "湖边小路")}
