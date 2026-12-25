"""Use the HTTP boundary for acceptance tests. No private player material."""
import asyncio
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
        model.stance = dict(stance=stance, quote=line if match else "我想不起來了。")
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
