"""Race and integrity checks for the overlap of generation, review and local voice."""
import asyncio
import json

import pytest

from yining_agent.review_stream import ReviewStream
from yining_agent.stream_audit import ClosedFields, DraftAudit
from yining_agent.turn_proposal import JointStream


@pytest.mark.parametrize("width", [1, 3, 19, 4000])
def test_observer_only_sees_closed_nested_values(width):
    phrase = '「},」裡有 " 和 \\，以及 ,{} 和 ,[]。'
    rows = []
    fields = ClosedFields(rows.append)
    wire = json.dumps(dict(delivery=dict(speech=phrase, refs=["e2", "e0"], move="speak"),
                           mind=["a", "b", "c"]), ensure_ascii=False)
    for i in range(0, len(wire), width):
        fields.feed(wire[:i+width], i)
    for row in rows:
        line = row.get("delivery", {})
        if "speech" in line:
            assert line["speech"] == phrase
        if "refs" in line:
            assert line["refs"] == ["e2", "e0"]
    assert any(row.get("delivery", {}).get("move") == "speak" for row in rows)


@pytest.mark.parametrize("change", ["none", "schema", "evidence", "quote", "type", "emotion"])
def test_audit_matches_the_exact_final_projection(change):
    async def run():
        calls = []

        async def check(mode, view):
            calls.append(mode)
            return len(calls)

        trace = {}
        job = DraftAudit(check, trace)
        view = dict(quote="原句", evidence={"e0": "自己的"}, state=[1], flag=True)
        job.offer(False, view)
        await asyncio.sleep(0)
        if change == "quote":
            view["quote"] = "改過"
        elif change == "evidence":
            view["evidence"]["e0"] = "別人的"
        elif change == "type":
            view["flag"] = 1
        elif change == "emotion":
            view["state"][0] = 0
        result = await job.resolve(change == "schema", dict(reversed(list(view.items()))))
        assert result == (1 if change == "none" else 2)
        assert trace["audit_reused"] is (change == "none")
        await job.reset()

    asyncio.run(run())


def test_audit_runs_before_generation_finishes_and_is_retired_on_transport_retry():
    async def run():
        entered, retired = asyncio.Event(), asyncio.Event()

        async def review(mode, view):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                retired.set()

        job = DraftAudit(review, {})
        row = dict(who="self", event="none", confidence=.97, new_facts=[], recall=False,
                   appraisal=[4, 2, 5, 0, 2, 3, 0, 0], feeling=[1, 0, 0, 0, 1, 0, 0, 0],
                   reliability=0, delivery=dict(speech="晚一點吧。", refs=[], move="speak"))

        async def pieces():
            yield json.dumps(row)[:-2] + ','
            await asyncio.wait_for(entered.wait(), .5)
            raise BrokenPipeError

        def start(line):
            job.offer(True, dict(speech=line.speech))

        input_started, input_retired = asyncio.Event(), asyncio.Event()

        async def check_input(candidate):
            input_started.set()
            try:
                await asyncio.Event().wait()
            finally:
                input_retired.set()

        async with JointStream(ReviewStream({"facts"}, check_input), None, start_audit=start,
                               reset_audit=job.reset) as stream:
            with pytest.raises(BrokenPipeError):
                await stream.consume(pieces())
            assert input_started.is_set()
            await stream.discard_partial()
            assert input_retired.is_set()
            assert retired.is_set() and job.task is None and not stream.line

    asyncio.run(run())


def test_incomplete_or_malformed_prefix_never_produces_final_delivery():
    async def run():
        async def parts():
            yield '{"delivery":{"speech":"還沒說完", "refs":['

        async with JointStream(ReviewStream(set(), None), None) as stream:
            with pytest.raises(ValueError):
                await stream.consume(parts())
            assert stream.line is None

    asyncio.run(run())


def test_speech_can_start_before_the_actor_finishes_its_reading():
    async def run():
        seen = []
        async def check_input(row):
            return True

        async def pieces():
            yield '{"appraisal":[3,0,3,2,3,0,0,1],"delivery":{"speech":"嗯，好。","refs":[],"move":"speak",'
            assert seen == ["嗯，好。"]
            yield '"strength":0.6,"tone":"soft","gaze":"player","face":"relaxed","gesture":"nod"},'
            yield '"who":"self","event":"none","confidence":0.95,"recall":false,'
            yield '"feeling":[1,0,0,0,0,0,1,0],"reliability":0,"new_facts":[]}'

        async with JointStream(ReviewStream({"facts"}, check_input), None,
                               start_audit=lambda line: seen.append(line.speech)) as stream:
            await stream.consume(pieces())
            assert stream.line.speech == "嗯，好。" and stream.standalone
            assert stream.trace["stream_chunks"] == 4

    asyncio.run(run())


def test_related_history_is_bounded_and_does_not_resurrect_hidden_records():
    from types import SimpleNamespace
    from yining_agent.memory.context import related_sources

    def record(key, day, *links):
        return SimpleNamespace(id=key, day=day, related_event_ids=links)

    ancestors = [record(str(index), 2) for index in range(20)]
    current = record("now", 4, "hidden", "next", "now", "0", "0", *[r.id for r in ancestors])
    visible = [(r, {}) for r in [current, record("next", 5), *ancestors]]
    assert related_sources([current], visible) == ancestors[:8]
    assert not related_sources([record("unverified", 3, "1")], visible)
    assert not related_sources([record("legacy", 4)], visible)
