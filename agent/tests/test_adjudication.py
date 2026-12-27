"""Use the HTTP boundary for acceptance tests. No private player material."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_episodes import app, ask, memories
from yining_agent import adjudication, episodes
from yining_agent.review_stream import ReviewStream


@pytest.mark.parametrize("stance,match,blocked", [
    ("abstention", True, False), ("abstention", False, True), ("assertion", True, True),
])
def test_abstention_is_about_the_whole_utterance(stance, match, blocked):
    with app() as (c, model):
        line = "我想不起來了。" if not blocked else "好像是三樓，我想不起來了。"
        model.stance = dict(stance=stance, answerable=False, quote=line if match else "我想不起來了。")
        tr, _, _ = ask(c, model, "我爸住幾樓？", who="question", recall=True,
                       spoken=line, grounded="unsupported", verdict="unsupported")
        assert bool(tr["error"]) == blocked
        assert bool(tr.get("abstention_verified")) != blocked


def test_retrieved_candidates_are_not_required_citations():
    with app() as (c, model):
        ask(c, model, "我的帽子是米白色，手套是紅色。",
            facts=[["帽子", "顏色", "米白色", "add", ""], ["手套", "顏色", "紅色", "add", ""]])
        tr, _, _ = ask(c, model, "我的帽子是什麼顏色？", who="question", recall=True,
                       spoken="米白色。", grounded="memory", refs=["e0"], update={"select": ["e0", "e1"]})
        assert not tr["error"]


@pytest.mark.parametrize("field,value", [
    ("agent", "other"), ("recipient", "unclear"), ("quote", "沒有出現的原文"), ("event", "none")
])
def test_blind_event_review_requires_roles_and_source(field, value):
    with app() as (c, model):
        model.secondary = {field: value}
        ask(c, model, "下周我保證帶你去看展。", event="promise")
        assert not any(x["value"] == "promise" for x in memories(c))
        assert not (model.review_input["candidate"].keys() & {"who", "link", "event", "mind"})
        assert "以寧草稿" not in model.review_input


def test_parallel_promises_conflicting_links_leave_both_open():
    with app() as (c, model):
        ask(c, model, "明天我答應帶你去溜冰。", event="promise")
        ask(c, model, "我還答應送你一副耳環。", event="promise")
        model.secondary = {"parent": "e1"}
        tr, _, _ = ask(c, model, "耳環給你，我做到了。", event="fulfillment", link="e0")
        assert not tr["linked_event"]
        assert sum(x["value"] == "promise" for x in memories(c)) == 2
        assert not any(x["value"] == "fulfillment" for x in memories(c))


def test_arbitrator_can_resolve_a_misreading_without_inventing_remorse():
    with app() as (c, model):
        text = "我確實沒來，害你空等。"
        model.secondary = {"event": "breach"}
        model.arbitration = dict(event="breach", agent="player", recipient="yining", quote=text)
        ask(c, model, text, event="apology")
        assert model.reclassified == "breach"
        assert model.actor_input["confirmed_decision"]["emotion"]["sadness"] == 5
        assert any(x["value"] == "breach" for x in memories(c))
        assert not any(x["value"] == "apology" for x in memories(c))


def test_shared_names_need_a_distinguishing_role():
    from yining_agent.memory.context import Directory
    rows = [SimpleNamespace(binding=SimpleNamespace(subject=name))
            for name in ("同系的阿任", "教練阿任", "阿任")]
    book = Directory(rows, [], {}, {}, {}, 1)
    assert all(book.ambiguous("阿任最常吃什麼？", row) for row in rows)
    assert [book.ambiguous("同系那個阿任呢？", row) for row in rows] == [False, True, True]
    assert episodes.same_subject("同系的阿任", "同系那位阿任")
    assert not episodes.same_subject("教練阿任", "同系那位阿任")


def test_uncorroborated_reference_is_not_proof():
    review = adjudication.SpeechAudit(grounded="memory", roles="aligned", answers=[], speech="ok")
    read = SimpleNamespace(recall=True, select=["e0"])
    line = SimpleNamespace(refs=["e1"])
    assert adjudication.speech_issue(review, line, read, {"e0": {}, "e1": {}})
    review = review.model_copy(update={"grounded": "unknown"})
    assert adjudication.speech_issue(review, SimpleNamespace(refs=[]), read, {"e0": {}})


@pytest.mark.parametrize("final,checks", [(1, 1), (True, 2), (2, 2)])
def test_speculation_is_bound_to_the_exact_final_projection(final, checks):
    async def run():
        checked = []

        async def judge(candidate):
            checked.append(candidate["x"])
            return candidate["x"]

        async def pieces():
            yield '{"x":1,'
            await asyncio.sleep(0)
            assert checked == [1]
            yield '"more":"complete"}'

        async with ReviewStream({"x"}, judge) as review:
            await review.consume(pieces())
            value = await review.resolve(SimpleNamespace(model_dump=lambda **kw: {"x": final}))
            assert type(value) is type(final) and value == final
            assert len(checked) == checks
    asyncio.run(run())


def test_stream_cancellation_joins_the_pending_critic():
    async def run():
        complete = asyncio.Event()

        async def judge(candidate):
            try:
                await asyncio.Event().wait()
            finally:
                complete.set()

        async def pieces():
            yield '{"x":1,'
            await asyncio.sleep(0)
            raise asyncio.CancelledError

        with pytest.raises(asyncio.CancelledError):
            async with ReviewStream({"x"}, judge) as review:
                await review.consume(pieces())
        assert complete.is_set()
    asyncio.run(run())


def test_inconsistent_explicit_owners_cannot_cross_write():
    with app() as (c, model):
        model.secondary = {"subjects": {"0": "鄰居欣欣"}}
        tr, _, _ = ask(c, model, "學伴欣欣喜歡滑雪，鄰居欣欣愛重訓。",
                       who="other", facts=[["學伴欣欣", "運動", "重訓", "add", ""]])
        assert tr["claims"] == ["unbound"] and tr["coverage_retry"]
        assert not any(m.get("binding") for m in memories(c))


def test_present_claim_cannot_discard_an_invalid_reference():
    with app() as (c, model):
        tr, _, _ = ask(c, model, "晚餐吃麵好不好？", refs=["e999"])
        assert tr["error"] == "review_time"


@pytest.mark.parametrize("omission,expected", [("", False), ("不存在的文字", False), ("陶藝", True)])
def test_only_grounded_omissions_justify_reextracting_a_turn(omission, expected):
    with app() as (c, model):
        model.secondary = dict(coverage=False, omission=omission)
        tr, _, _ = ask(c, model, "我一直想學陶藝。")
        assert bool(tr.get("coverage_retry")) == expected


def test_auditor_must_not_certify_abstention_when_evidence_answers():
    line = SimpleNamespace(speech="這個我不記得。")
    verdict = adjudication.Uncertainty(stance="abstention", quote=line.speech, answerable=True)
    assert not verdict.matches(line)


def test_new_facts_alias_has_one_unambiguous_meaning():
    packet = dict(who="other", event="none", confidence=1, recall=False,
                  new_facts=[["建築師", "姓氏", "簡", "add", ""]],
                  appraisal=[0] * 8, feeling=[0] * 8, reliability=0)
    assert episodes.decode(json.dumps(packet), {}).facts[0][:3] == ("建築師", "姓氏", "簡")
    with pytest.raises(ValueError):
        episodes.decode(json.dumps(dict(packet, facts=[])), {})


@pytest.mark.parametrize("speech,answers,issue", [
    ("是木製的。", ["e1"], ""),
    ("是木製的。", [], "missing"),
    ("你說有兩百公分。", ["e1"], "unsupported"),
])
def test_citation_of_one_field_is_not_evidence_for_another(speech, answers, issue):
    audit = adjudication.SpeechAudit(grounded="memory", roles="aligned", answers=answers, speech="ok")
    read = SimpleNamespace(recall=True, select=["e1"])
    line = SimpleNamespace(speech=speech, refs=["e1"])
    eligible = {"e1": dict(subject="櫃子", attribute="材質", value="木製")}
    assert adjudication.speech_issue(audit, line, read, eligible) == issue


@pytest.mark.parametrize("changed", [False, True])
def test_voice_preview_matches_reserved_tone_only_when_final_style_agrees(monkeypatch, changed):
    from yining_agent import acting, episode_flow, speech
    from yining_agent.preview import SpeechPreview

    preview = SpeechPreview()
    monkeypatch.setattr(preview, "_start", lambda body: (b"checked", iter(())))
    try:
        line = SimpleNamespace(speech="留給我看看好嗎？", strength=.83, tone="serious",
                               face="neutral", gaze="player", gesture="nod", move="speak")
        ticket = episode_flow.ready_for_voice(SimpleNamespace(preview=preview), line,
                                              SimpleNamespace(appraisal=[0] * 7 + [6]))
        mind = SimpleNamespace(reserve=0 if changed else 6 / 9)
        style = speech.delivery(SimpleNamespace(**acting.direct(line, mind)))
        body = SimpleNamespace(text=line.speech, **style.model_dump())
        assert preview.take(body) is None
        preview.commit(ticket, SimpleNamespace(provider="chat:test", actions=[],
                                               speech_before=line.speech, speech_style=style))
        assert (preview.take(body) is None) == changed
    finally:
        preview.close()


def test_unknown_label_does_not_exempt_a_guess_from_review():
    with app(mode="NoMemory") as (c, model):
        guess = "也許你住在四樓？我不確定。"
        model.stance = dict(stance="assertion", answerable=False, quote=guess)
        tr, _, _ = ask(c, model, "我住幾樓？", who="question", recall=True, spoken=guess,
                       grounded="unknown")
        assert tr["error"] == "review_unsupported" and not tr["abstention_verified"]


@pytest.mark.parametrize("speech,assumption", [
    ("那天演出散場後的事，我不記得了。", "那天演出散場後"),
    ("你姊姊當時沒有講過吧？", "你姊姊當時沒有講過"),
    ("上回搬家的時候？什麼顏色我沒印象。", "上回搬家的時候"),
])
def test_unverified_background_cannot_hide_inside_an_abstention(speech, assumption):
    vote = adjudication.Uncertainty(stance="abstention", quote=speech, answerable=False,
                                    assumed_context=assumption)
    assert not vote.matches(SimpleNamespace(speech=speech))


def test_repair_after_an_assumed_premise_drops_unrelated_evidence():
    with app() as (client, model):
        ask(client, model, "我喜歡紅茶。", facts=[("我", "飲料", "紅茶", "add", "", "drink")])
        speech = "那場演唱會的事情，我不確定。"
        model.stance = dict(stance="abstention", quote=speech, answerable=False,
                            assumed_context="那場演唱會")
        trace, frames, _ = ask(client, model, "我們去聽演唱會坐在哪？", who="question",
                               recall=True, spoken=speech, grounded="unknown")
        assert trace["unsupported_premise"] and trace["evidence_free_repair"]
        assert model.actor_input["玩家詢問一段無法確認的經歷"]
        assert "玩家剛說" not in model.actor_input
        assert model.review_input["player"] == "我們去聽演唱會坐在哪？"
        assert not model.actor_input["evidence"]
        assert frames[-1]["speech_before"] != speech


@pytest.mark.parametrize("fragment,recognized", [
    ("這個我不清楚", True), ("這個我不清楚。", True), ("我不清楚", False),
    ("你沒說過", False), ("這個我不清楚，你以前沒告訴我", False),
])
def test_uncertain_admission_preserves_entire_clause(fragment, recognized):
    line = "這個我不清楚，你以前沒告訴我。"
    result = adjudication.Uncertainty(stance="abstention", quote=line,
                                      answerable=False, admission=fragment)
    assert bool(result.independent_clause(line)) == recognized
    assert not result.independent_clause(line + "啊")
    assert not result.model_copy(update={"answerable": True}).independent_clause(line)


@pytest.mark.parametrize("accepted", [True, False])
def test_clipped_admission_requires_independent_review_and_cannot_act(accepted):
    with app() as (client, model):
        line = "我想不起來，你之前應該沒提過。"
        model.stance = dict(stance="assertion", quote=line, answerable=False,
                            admission="我想不起來", assumed_context="你之前應該沒提過")
        original = model._complete

        async def judge(job):
            if job["messages"][0]["content"].startswith(episodes.BOUNDARY + adjudication.ADMISSION):
                assert json.loads(job["messages"][-1]["content"]) == {"speech": "我想不起來。"}
                return json.dumps(dict(quote="我想不起來。", uncertainty_only=True, fact_free=accepted))
            return await original(job)

        model._complete = judge
        trace, frames, _ = ask(client, model, "我朋友當時帶來什麼？", who="question",
                               recall=True, grounded="unknown", spoken=line)
        assert bool(trace["error"]) != accepted
        assert not frames[-1]["actions"] and not frames[-1]["memory_refs"]
        assert (frames[-1]["speech_before"] == "我想不起來。") == accepted
