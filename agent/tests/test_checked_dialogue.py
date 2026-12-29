"""No requests leave the test process. Test timing independently of speech content."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_episodes import app, ask
from test_verified_opening import Preview
from yining_agent import adjudication, episode_flow, lookup_review, oral
from yining_agent.review_contracts import QuestionWire
from yining_agent.structured_output import response_format


def example():
    return dict(questions=[("memory", "哪里"), ("memory", "什么时候")],
                以寧草稿=dict(speech="在码头，星期三。", refs=["e1"], move="speak"),
                evidence={"e1": {}}, scene={})


def vote(**changes):
    fields = dict(roles="aligned", personal="none", speech="ok", special=False, period="current",
                  answers=["e1"], spans=["码头", "星期三"], independent=True)
    return lookup_review.LookupVote(**{**fields, **changes})


def test_review_cannot_authorize_repeated_ranges_or_unavailable_sources():
    view = example()
    model = SimpleNamespace(live_format="json_schema")
    assert response_format(model, lookup_review.LookupVote)["json_schema"]["strict"]
    assert not lookup_review.eligible(model, view, view["questions"])
    one = view["questions"][:1]
    assert lookup_review.eligible(model, view, one)
    assert not lookup_review.eligible(model, dict(view, event_scope={"window": "last_turn"}), one)
    assert not lookup_review.eligible(model, dict(view, evidence={"e1": {"status": "superseded"}}), one)
    assert vote().project(view).independent
    assert not vote(spans=["码头", "码头"]).project(view).independent
    assert vote(answers=["e2"]).project(view).speech == "unsupported"
    assert vote(special=True).project(view) is None
    assert vote(speech="owner", special=True, answers=[]).project(view).speech != "ok"
    for refs in ([{}], 1, None, True, ["e2"]):
        view["以寧草稿"]["refs"] = refs
        assert not lookup_review.eligible(model, view, one)


def test_sealed_style_only_warms_audio_until_header_and_independent_review():
    preview = Preview()
    opening = oral.Opening(SimpleNamespace(preview=preview), None, SimpleNamespace(handles={}), [], {}, 0, None)
    line = dict(speech="等下再说吧。", refs=[], move="speak", tone="serious", face="neutral",
                gaze="player", gesture="none", strength=.5)
    row = dict(route="present", delivery=line, hide=0)
    opening.prepare(dict(row, hide=11))
    assert not preview.started
    opening.prepare(row)
    assert preview.started == [line["speech"]] and not preview.commits
    opening.offer(dict(row, who="self", event="none", recall=False, period="current", select=[],
                       target="", action="none", independent=True))
    assert opening.header and len(preview.started) == 1 and not preview.commits


@pytest.mark.parametrize("approved", [False, True])
def test_disputed_line_is_never_released_even_on_recovery(approved):
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        client.app.state.core.preview = Preview()
        original = model._complete
        model.secondary = {"action": False}
        phrase = "我现在有点拿不准。"

        async def complete(job):
            prompt = job["messages"][0]["content"]
            if adjudication.ALTERNATIVES in prompt:
                assert json.loads(job["messages"][-1]["content"]) == {}
                return json.dumps({"options": [phrase, "我没把握。"]})
            if adjudication.ADMISSION in prompt:
                assert json.loads(job["messages"][-1]["content"]) == {"speech": phrase}
                return json.dumps(dict(quote=phrase, uncertainty_only=True, fact_free=approved))
            return await original(job)

        model._complete = complete
        line = "你上周明明去过海边。"
        trace, frames, _ = ask(client, model, "你怎么看今天的天气？", verdict="missing", spoken=line)
        result = frames[-1]
        assert result["speech_before"] != line and not result["actions"]
        assert trace.get("clarification", False) is approved
        assert (result["speech_before"] == phrase) is approved


@pytest.mark.parametrize("kinds,isolated", [(["memory"], True), (["memory", "feeling"], False)])
def test_empty_evidence_does_not_discard_independent_questions(kinds, isolated):
    source = SimpleNamespace(questions=[(kind, "") for kind in kinds], disclosures=[], presentation="voice")
    assert episode_flow.isolated_gap(SimpleNamespace(missing=True), source) is isolated
    source.disclosures = ["我换了一份工作"]
    assert not episode_flow.isolated_gap(SimpleNamespace(missing=True), source)


def test_constrained_recovery_returns_questions_but_no_ownership_or_action(monkeypatch):
    judge = SimpleNamespace(live_format="json_schema")
    wires = []

    async def reply(*args, schema, **kwargs):
        wires.append(schema)
        if len(wires) == 1:
            return "{}"
        assert schema is QuestionWire
        obj = response_format(judge, schema)["json_schema"]["schema"]
        assert not {"owner", "presentation", "disclosures"}.intersection(obj["properties"])
        return json.dumps(dict(question="other", questions=[dict(kind="memory", span="u0")],
                               event_window="previous_visit", event_domain="life"))

    monkeypatch.setattr(episode_flow, "request", reply)
    trace = {}
    scope = asyncio.run(episode_flow.read_source(judge, "上次我去过哪里？", trace))
    assert len(wires) == 2 and trace["source_recovered"]
    assert scope.questions and scope.event_domain == "life" and scope.event_window == "previous_visit"
    assert scope.owner == "unclear" and scope.presentation == "voice" and not scope.disclosures


def test_lost_coverage_never_starts_a_doomed_speech_vote(monkeypatch):
    from yining_agent import source_scope

    original = episode_flow.audit
    votes = []

    async def unavailable(judge, message, view, schema, trace, timer):
        if schema in (source_scope.QuestionScope, source_scope.SourceScope):
            raise asyncio.TimeoutError
        if timer == "speech_review_ms":
            votes.append(schema)
        if schema is adjudication.Admission:
            return schema(quote=view["speech"], uncertainty_only=False, fact_free=False)
        return await original(judge, message, view, schema, trace, timer)

    monkeypatch.setattr(episode_flow, "audit", unavailable)
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        client.app.state.core.preview = Preview()
        model.secondary = {"action": False}
        trace, frames, _ = ask(client, model, "你还记得那家店吗？", who="question", recall=True)
        assert trace["coverage_unverified"] and trace["error"] == "review_missing"
        assert not votes and not frames[-1]["actions"]


@pytest.mark.parametrize("truncated", [True, False])
def test_streamed_vote_requires_a_clean_end(monkeypatch, truncated):
    from yining_agent.model_request import request

    monkeypatch.setenv("YINING_STREAM_REVIEWS", "1")
    seen = []

    async def events(job):
        seen.append(job["response_format"]["json_schema"]["name"])
        # Syntactically complete before the transport reports a fault.
        yield '{"question":"other","questions":[],"event_domain":"any","event_window":"any"}'
        if truncated:
            raise ValueError("incomplete_response")

    judge = SimpleNamespace(model="fixture", limit_field="max_tokens", effort="", events=events,
                            live_format="json_schema")
    pending = request(judge, "Review.", {}, 150, schema=QuestionWire, stage="source")
    if truncated:
        with pytest.raises(ValueError, match="incomplete_response"):
            asyncio.run(pending)
    else:
        assert QuestionWire.model_validate_json(asyncio.run(pending)).questions == []
    assert seen == ["QuestionWire"]
