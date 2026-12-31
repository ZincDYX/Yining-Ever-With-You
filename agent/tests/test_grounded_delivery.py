"""The audio path may speculate, but only matching evidence and a final envelope can authorize it."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_episodes import app, ask
from test_grounded import script, turn
from test_verified_opening import Preview
from yining_agent import grounded, grounded_speech, perspective


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "grounded")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")


def properties():
    return {"e0": dict(subject="我", attribute="职业", value="设计师"),
            "e1": dict(subject="我室友", attribute="乐器", value="小号")}


def reply(text):
    return grounded.Line(**turn(text, kind="memory", refs=["e1", "e0"])["line"])


def test_missing_subjects_require_independent_alignment_in_order_spoken():
    memory = properties()
    check = grounded_speech.assess(reply("你是设计师，乐器是小号。"), memory)
    projected = perspective.views(memory)
    assert check.questions(projected) == ["设计师", "小号"]
    expected = [projected["e0"]["subject"], projected["e1"]["subject"]]
    assert check.supports(expected, projected)
    for bad in ([], ["?", "?"], expected[::-1], expected[:1], expected * 2):
        assert not check.supports(bad, projected)


@pytest.mark.parametrize("speech", ["你室友是设计师，你吹小号。", "设计师。", "设计师、小号、小号。"])
def test_explicit_conflict_missing_and_duplicate_answers_are_not_ellipsis(speech):
    with pytest.raises(ValueError, match="wrong_owner"):
        grounded_speech.assess(reply(speech), properties())


@pytest.mark.parametrize("damaged", [False, True])
def test_review_overlaps_gesture_but_invalid_tail_cannot_publish(damaged):
    with app() as (client, provider):
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        answer = turn("要一起逛逛吗？")["line"]
        script(provider, [turn(answer["speech"])], ["ok"])
        complete = provider._complete
        voted = asyncio.Event()

        async def review(job):
            raw = await complete(job)
            if job["response_format"]["json_schema"]["name"] == "ImmediateReview":
                voted.set()
            return raw

        async def generate(job):
            before = grounded.Utterance.project(answer).model_dump()
            yield '{"line":' + json.dumps(before)[:-1] + ','
            await asyncio.wait_for(voted.wait(), timeout=2)
            assert not preview.started
            yield '"tone":"gentle","strength":0.6,'
            await asyncio.sleep(0)
            assert preview.started == [answer["speech"]]
            assert not preview.commits
            if damaged:
                yield '"speech":"bad",'
            yield '"gaze":"away","gesture":"look_away"}}'

        provider.events, provider._complete = generate, review
        trace, _, _ = ask(client, provider, "陪我出去走走？")
        assert voted.is_set()
        if damaged:
            assert trace["error"] and not preview.commits
        else:
            assert not trace["error"] and len(preview.commits) == 1
            assert trace["oral_review_ms"] <= trace["envelope_ms"] <= trace["oral_release_ms"]
            assert preview.commits[0].gaze.kind == "away"


@pytest.mark.parametrize("slow", ["records", "affect"])
def test_either_reader_can_finish_its_proof_without_the_other(monkeypatch, slow):
    async def run():
        arrived = asyncio.Event()
        trace = {}

        async def records(*args):
            if slow == "records":
                await asyncio.wait_for(arrived.wait(), 1)
            return []

        async def affect(*args, personal=False):
            assert not personal  # No continuity packet or excerpt consent in this fixture.
            if slow == "affect":
                await asyncio.wait_for(arrived.wait(), 1)
            return None

        async def verify(raw, *args):
            if slow == "affect":
                arrived.set()
            return raw

        async def confirm(*args):
            if slow == "records":
                arrived.set()
            return None

        monkeypatch.setattr(grounded, "read_records", records)
        monkeypatch.setattr(grounded, "read_affect", affect)
        monkeypatch.setattr(grounded, "verify_revisions", verify)
        monkeypatch.setattr(grounded, "corroborate", confirm)
        core = SimpleNamespace(mode="FullSystem", provider=SimpleNamespace(reviewer=None))
        req = SimpleNamespace(input=SimpleNamespace(text="早安"))
        book = SimpleNamespace(evidence={})
        result = await grounded.observe(core, {"player": req.input.text}, req, book, trace, grounded.perf_counter())
        assert result == dict(affect=None, facts=[])
        assert arrived.is_set() and "records_ready_ms" in trace and "relationship_ready_ms" in trace

    asyncio.run(run())


@pytest.mark.parametrize("slow", [0, 1])
def test_stalled_proof_loses_no_completed_sibling_and_cannot_write_late(slow, monkeypatch):
    async def run():
        published = asyncio.get_running_loop().create_future()
        published.set_result("delivered")
        monkeypatch.setattr(grounded.reactions, "opening_signal", lambda: published)
        monkeypatch.setattr(grounded, "POST_SPEECH_SECONDS", .55)
        trace = {}
        jobs = [asyncio.create_task(asyncio.sleep(30 if i == slow else 0, result="checked")) for i in range(2)]
        try:
            result = await grounded.completed_readings(jobs, trace)
        finally:
            await grounded.finish(*jobs)
        assert trace["reading_timeout"] and trace["incomplete_input"]
        assert result[slow] is None and result[1 - slow] == "checked"
        assert jobs[slow].cancelled() and published.result() == "delivered"

    asyncio.run(run())

@pytest.mark.parametrize("verdict,permitted", [("cited", True), ("present", False), ("unfounded", False)])
def test_semantic_and_literal_evidence_must_agree(monkeypatch, verdict, permitted):
    from yining_agent import grounded_review as guard

    memory = properties()
    words = reply("你是设计师，乐器是小号。")
    checked = grounded_speech.assess(words, memory)
    projected = perspective.views(memory)
    actor = dict.fromkeys(("day", "relationship", "player", "recent", "character", "profile", "state", "senses", "roles"))
    actor["memory"] = projected

    async def audit(_, prompt, data, *args, **kwargs):
        assert data["mentions"] == ["设计师", "小号"] and data["available"] == {}
        return json.dumps(dict(verdict="ok", basis=verdict,
                               owners=[projected["e0"]["subject"], projected["e1"]["subject"]]))

    monkeypatch.setattr(guard, "request", audit)
    reason, result = asyncio.run(guard.review(None, actor, (checked, object(), words.refs), None, None, {}))
    assert (reason == "ok") is permitted and bool(result) is permitted


@pytest.mark.parametrize("sources,permitted", [(["e1", "e0"], True), (["e0", "e0"], False),
                                               (["e7"], False), ([], False)])
def test_missing_ids_require_independent_sources_and_literal_proof(sources, permitted):
    from yining_agent import grounded_review as guard

    memory = properties()
    raw = grounded.Line(**turn("你是设计师，你室友吹小号。")["line"])
    options = guard.mentioned_properties(raw, memory)
    book = SimpleNamespace(evidence=memory, ambiguous=lambda *args: False,
                           handles={k: SimpleNamespace(id=k) for k in memory})
    req = SimpleNamespace(input=SimpleNamespace(text="我们俩分别是什么？"))
    if permitted:
        proposal, rows = guard.bind_sources(raw, sources, options, book, req)
        assert proposal.speech_before == raw.speech and [r.id for r in rows] == sources
        assert proposal.actions == []
    else:
        with pytest.raises(ValueError):
            guard.bind_sources(raw, sources, options, book, req)


@pytest.mark.parametrize("status,valid", [("corrected", ["current"]), ("active", ["former"])])
def test_old_values_cannot_be_reintroduced_on_an_unreferenced_line(status, valid):
    from yining_agent import grounded_review as guard

    memory = {"e0": dict(properties()["e0"], status=status, valid_for=valid)}
    line = grounded.Line(**turn("你是设计师。")["line"])
    assert not guard.mentioned_properties(line, memory)


def test_an_independent_verdict_cannot_move_a_property_between_people():
    from yining_agent import grounded_review as guard

    draft = grounded.Line(**turn("你室友是设计师，你吹小号。")["line"])
    with pytest.raises(ValueError, match="wrong_owner"):
        guard.bind_sources(draft, ["e0", "e1"], properties(), SimpleNamespace(evidence=properties()), None)


@pytest.mark.parametrize("sources", [["e0"], ["e1"]])
def test_a_partial_vote_cannot_authorize_an_extra_spoken_value(sources):
    from yining_agent import grounded_review as guard

    raw = grounded.Line(**turn("你是设计师，你吹小号。")["line"])
    with pytest.raises(ValueError, match="missing"):
        guard.bind_sources(raw, sources, properties(), None, None)


def test_coverage_is_by_longest_distinct_value_not_number_of_rows():
    from yining_agent import grounded_review as guard

    memory = {k: dict(subject=person, attribute="常去的城市", value=value)
              for k, person, value in (("e0", "我", "东京"), ("e1", "我室友", "京"), ("e2", "我堂姐", "东京"))}
    raw = grounded.Line(**turn("你常去东京。")["line"])
    book = SimpleNamespace(evidence=memory, ambiguous=lambda *args: False,
                           handles={k: SimpleNamespace(id=k) for k in memory})
    req = SimpleNamespace(input=SimpleNamespace(text="我常去哪？"))
    _, chosen = guard.bind_sources(raw, ["e0"], memory, book, req)
    assert [m.id for m in chosen] == ["e0"]


@pytest.mark.parametrize("failure", ["deadline", "transport", "valid_empty"])
def test_missing_assessment_quarantines_experiences_but_keeps_distinct_properties(monkeypatch, failure):
    async def run():
        text = "我的专长是书法。我改了展览的日期。"
        props = dict(subject="我", quote="u0", attribute="专长", value="书法", domain="attribute",
                     operation="add", previous="", antecedent="")
        event = dict(props, quote="u1", attribute="展览", value="日期", domain="experience")

        async def records(*args):
            return [props, event]

        async def produce(*args, **kwargs):
            if failure == "deadline":
                await asyncio.sleep(60)
            if failure == "transport":
                raise asyncio.TimeoutError
            return '{"affect":null}'

        async def join(tasks, trace):
            if failure == "deadline":
                return await tasks[0], None
            return await asyncio.gather(*tasks)

        monkeypatch.setattr(grounded, "read_records", records)
        monkeypatch.setattr(grounded, "request", produce)
        monkeypatch.setattr(grounded, "completed_readings", join)
        core = SimpleNamespace(mode="FullSystem", provider=SimpleNamespace(reviewer=None))
        req = SimpleNamespace(input=SimpleNamespace(text=text))
        packet = dict(player=text, day=1, units=grounded.source_units(text), memory={}, state={}, relationship=[])
        trace = {}
        result = await grounded.observe(core, packet, req, SimpleNamespace(evidence={}), trace,
                                        grounded.perf_counter())
        expected = ["attribute", "experience"] if failure == "valid_empty" else ["attribute"]
        assert [item["domain"] for item in result["facts"]] == expected
        assert bool(trace.get("relationship_unavailable")) == (failure != "valid_empty")

    asyncio.run(run())
