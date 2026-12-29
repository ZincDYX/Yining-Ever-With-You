"""The scheduler may remove duplicate work but never supply an authority."""
import asyncio
from types import SimpleNamespace

import httpx
import pytest

from yining_agent import episode_flow, model_request
from yining_agent.adjudication import InputAudit
from yining_agent.dialogue import error_code, fallback_label
from yining_agent.memory.facts import Claim
from yining_agent.review_stream import ReviewStream
from yining_agent.source_scope import SourceScope
from yining_agent.turn_review import TurnReview


def additions():
    facts = [Claim("我", "專業", "建築", "add", ""), Claim("表姐", "專業", "雕塑", "add", "")]
    return SimpleNamespace(facts=facts, who="self", confidence=.93, select=[], event="none", link="",
                           target="", page="none", plan=["none"], affection_target="none",
                           plan_execution=False, recall=False, action="none",
                           model_dump=lambda **kw: {"facts": [f._asdict() for f in facts]})


@pytest.mark.parametrize("change", [
    {}, dict(coverage=False), dict(approved=[1]), dict(subjects={"0": "我", "1": "我"}),
    dict(citations={"0": "u1", "1": "u0"}), dict(temporary={"0": "今天"}),
    dict(event="care"), dict(antecedents={"1": "u0"}), dict(action=True),
])
def test_only_complete_independent_input_proof_avoids_another_read(change):
    async def run():
        calls = []
        text = "我讀建築，表姐讀雕塑。"
        current = SourceScope(owner="unclear", presentation="voice")
        other = SourceScope(owner="mixed", presentation="unspecified")
        read = additions()
        vote = InputAudit.model_validate({**dict(approved=[0, 1], direct=[0], coverage=True, event="none",
                                                 action=False, mind=True, subjects={"0": "我", "1": "表姐"},
                                                 citations={"0": "u0", "1": "u1"}), **change})

        async def verify(view):
            calls.append("input")
            return vote

        async def observe(*args):
            calls.append("source")
            return other

        first = SimpleNamespace(current=lambda: True, immediate=True, vote=SimpleNamespace(independent=True),
                                needs_blind=lambda *_: True, opening=SimpleNamespace(closed=False))
        turn = TurnReview(None, None, None, {"player": text, "recent": []}, {}, 0,
                          read_source=observe, review_reply=None, allow_parts=False, first=first)
        turn.observer = asyncio.create_task(asyncio.sleep(0, result=current))
        async with ReviewStream({"facts"}, verify) as review:
            review.start_validated(read)
            source = await turn.input_source(read, review)
            assert source is (other if change else current)
            assert await review.resolve(read) is vote
        await turn.close()
        assert calls == (["input", "source"] if change else ["input"])

    asyncio.run(run())


@pytest.mark.parametrize("exc", [model_request.ServiceUnavailable(), model_request.RateLimited(),
    httpx.HTTPStatusError("busy", request=httpx.Request("POST", "https://example.invalid"),
                          response=httpx.Response(503))])
def test_source_overload_never_starts_a_question_retry(monkeypatch, exc):
    calls = []

    async def refused(*args):
        calls.append(args[3])
        raise exc

    monkeypatch.setattr(episode_flow, "audit", refused)
    with pytest.raises(type(exc)):
        asyncio.run(episode_flow.read_source(None, "已经说过哪些事？", {}))
    assert len(calls) == 1
    assert fallback_label(error_code(exc)) in {"fallback:http_429", "fallback:http_503"}


def test_interrupt_during_observation_collects_the_inflight_failure(monkeypatch):
    async def run():
        entered = asyncio.Event()
        done = asyncio.Event()

        async def late_failure(*args):
            try:
                entered.set()
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                done.set()
                raise model_request.RateLimited() from None

        monkeypatch.setattr(episode_flow, "audit", late_failure)
        task = asyncio.create_task(episode_flow.read_source(None, "我们刚才聊到哪儿了？", {}))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert done.is_set()

    asyncio.run(run())
