import asyncio
import json

import pytest

from yining_agent import episode_flow, model_request, source_scope
from yining_agent.providers import ChatProvider
from yining_agent.review_stream import ReviewStream
from test_episodes import app, ask, memories


def test_slow_nonstreaming_vote_keeps_its_original_request():
    provider = ChatProvider("http://127.0.0.1/v1", "fixture", output="live")
    provider.budget = .6
    calls = []

    async def slow(job):
        calls.append(job)
        await asyncio.sleep(.4)
        return "complete"

    provider._complete = slow
    trace = {}
    result = asyncio.run(episode_flow.request(provider, "check", {}, 100, retry_trace=trace,
                                              stage="input_review"))
    assert result == "complete" and len(calls) == 1
    assert not trace.get("input_review_timeout_retry")


def test_prestarted_vote_never_reuses_a_different_projection():
    from types import SimpleNamespace

    async def run():
        calls = []

        async def check(projection):
            calls.append(projection["value"])
            return projection["value"]

        def candidate(value):
            return SimpleNamespace(model_dump=lambda mode: dict(value=value))

        async with ReviewStream({"value"}, check) as review:
            review.start_validated(candidate(1))
            await asyncio.sleep(0)
            assert calls == [1]
            assert await review.resolve(candidate(1)) == 1
            assert calls == [1]
            assert await review.resolve(candidate(2)) == 2
            assert calls == [1, 2]

    asyncio.run(run())


def test_active_stream_can_outlive_initial_silence_deadline_without_replay():
    model = ChatProvider("http://127.0.0.1/v1", "fixture", output="live")
    model.budget = .6
    attempts = []

    async def stream(job):
        attempts.append(job)
        for piece in ('{"a":', '1,', '"b":', '2}'):
            await asyncio.sleep(.1)
            yield piece

    model.events = stream
    review = ReviewStream({"missing"}, None)
    answer = asyncio.run(episode_flow.request(model, "read", {}, 100, review,
                                              retry_trace={}, stage="interpretation"))
    assert json.loads(answer) == {"a": 1, "b": 2}
    assert len(attempts) == 1


def test_idle_watch_starts_immediately_after_first_chunk_and_closes_generator():
    closed = []

    async def stalled():
        try:
            yield '{"x":'
            await asyncio.sleep(.3)
            yield '4}'
        finally:
            closed.append(True)

    with pytest.raises(asyncio.TimeoutError):
        asyncio.run(model_request._progressive(ReviewStream({"missing"}, None), stalled(), 1., max_gap=.04))
    assert closed == [True]


def test_timeout_and_structural_mismatch_do_not_multiply_retries():
    model = ChatProvider("http://127.0.0.1/v1", "fixture", output="live")
    calls = []

    async def bad(job):
        calls.append(job)
        if len(calls) == 1:
            raise asyncio.TimeoutError
        return "{}"

    model._complete = bad
    with pytest.raises(ValueError, match="invalid_judgment"):
        asyncio.run(episode_flow.audit(model, "judge", {}, episode_flow.SpeechAudit, {}, "speech_review_ms"))
    assert len(calls) == 2


def test_invalid_scope_gets_one_restricted_review_with_no_authority():
    model = ChatProvider("http://127.0.0.1/v1", "fixture", output="live")
    calls = []

    async def answer(job):
        calls.append(job)
        if len(calls) == 1:
            return '{"question":"bad","owner":"player","presentation":"show"}'
        return '{"question":"other","questions":[["memory","u0"]]}'

    model._complete = answer
    trace = {}
    scope = asyncio.run(episode_flow.read_source(model, "我的乐器是什么？", trace))
    assert len(calls) == 2 and trace["invalid_judgment"]
    assert scope.presentation == "voice" and scope.owner == "unclear"
    assert scope.questions == [("memory", "我的乐器是什么")]


@pytest.mark.parametrize("values", [[0, "u1"], [{"unit": 0}, {"id": 1}]])
def test_disclosures_map_only_to_present_source_units(values):
    data = dict(owner="unclear", presentation="unspecified", disclosures=values + [92])
    parsed = source_scope.SourceScope.model_validate(data).grounded("妹妹学吉他，我学打鼓。")
    assert parsed.disclosures == ["妹妹学吉他", "我学打鼓"]
    with pytest.raises(ValueError):
        source_scope.SourceScope.model_validate(dict(data, disclosures=[True]))


@pytest.mark.parametrize("confidence,expected", [(.98, True), (.51, False)])
@pytest.mark.parametrize("window,selection", [("current", ["e0"]), ("history", []), ("history", ["e0"])])
def test_update_references_are_not_recall_obligations_or_authority(confidence, expected, window, selection):
    with app() as (client, model):
        ask(client, model, "我常喝綠茶。", facts=[("我", "飲料", "綠茶", "add", "", "drink")])
        model.source_vote = dict(owner="player", owner_words="我", presentation="unspecified",
                                 disclosures=["u0"], questions=[], question="other")
        model.secondary = dict(citations={"0": "u0"}, subjects={"0": "我"}, direct=[0])
        trace, frames, _ = ask(client, model, "我現在換成喝咖啡了。",
                               facts=[("我", "飲料", "咖啡", "update", "e0", "drink")],
                               recall=True, update={"confidence": confidence, "select": selection, "period": window},
                               spoken="那我知道啦。")
        assert trace["revision_context"] and not trace["error"]
        assert not frames[-1]["memory_refs"] and not frames[-1]["actions"]
        assert bool(trace.get("fact_results")) == expected
        assert any(m["value"] == ("咖啡" if expected else "綠茶") for m in memories(client))


@pytest.mark.parametrize("change", ["question", "action", "wrong_version", "rejected", "different_value"])
def test_revision_projection_cannot_erase_a_real_question_or_grant_a_write(change):
    from types import SimpleNamespace as NS
    from yining_agent import resolution
    from yining_agent.memory.facts import Claim

    read = NS(who="self", event="none", action="none", period="current", plan=("none",), recall=True,
              select=["e1"], facts=[Claim("我", "常看的書", "詩集", "update", "e1", "book")])
    vote = NS(preference_request="unknown", approved=[0])
    source = NS(disclosures=["我現在看詩集"], premise="", questions=[], question="other", presentation="unspecified")
    assert resolution.revision_only(read, vote, source)
    if change == "question":
        source.questions = [("memory", "以前呢")]
    elif change == "action":
        read.action = "inspect"
    elif change == "wrong_version":
        read.select = ["e2"]
    elif change == "rejected":
        vote.approved = []
    else:
        source.disclosures = ["我現在看散文"]
    assert not resolution.revision_only(read, vote, source)


@pytest.mark.parametrize("status,expected", [("active", False), ("superseded", True)])
def test_independent_critic_sees_the_need_to_resolve_time_but_no_proposed_period(monkeypatch, status, expected):
    from yining_agent import adjudication

    def inspect(_judge, instruction, view, *args):
        assert (adjudication.VERSION_REVIEW in instruction) is expected
        assert "period" not in view and "select" not in view
        return "verified"

    monkeypatch.setattr(episode_flow, "audit", inspect)
    view = {"evidence": {"e0": {"status": status}}, "scene": {"objects": []}, "character": {}}
    assert episode_flow.review_reply(None, view, (), {}) == "verified"


@pytest.mark.parametrize("stage", ["interpretation", "response"])
@pytest.mark.parametrize("slow", [False, True])
def test_queued_stream_gets_one_request_within_the_existing_deadline(stage, slow):
    model = ChatProvider("http://127.0.0.1/v1", "fixture", output="live")
    model.budget = .8
    starts, closes, trace = [], [], {}

    async def generate(job):
        starts.append(True)
        try:
            # A slow but live queue can answer after the previous early
            # cutoff. A genuinely hung queue must still close on deadline.
            await asyncio.sleep(5. if slow else .55)
            yield '{"a":1}'
        finally:
            closes.append(True)

    model.events = generate
    check = ReviewStream({"missing"}, None)
    task = episode_flow.request(model, "read", {}, 100, check, retry_trace=trace, stage=stage)
    if slow:
        with pytest.raises(asyncio.TimeoutError):
            asyncio.run(task)
    else:
        assert json.loads(asyncio.run(task)) == {"a": 1}
    assert starts == closes == [True]
    assert stage + "_timeout_retry" not in trace
