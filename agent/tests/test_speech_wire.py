"""The wire constrains shape only. Compare the same votes with ordinary validation."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from yining_agent import adjudication, answer_parts, oral, speech_wire
from yining_agent.structured_output import response_format
from yining_agent.turn_proposal import PassiveCheck


def context():
    return {"以寧草稿": {"speech": "alpha; beta; gamma", "refs": [], "move": "speak"},
            "character": {"life": {"bio": "alpha"}}, "evidence": {}}


def compound():
    view = context()
    view["以寧草稿"]["refs"] = ["e8"]
    view["evidence"]["e8"] = {"subject": "玩家本人"}
    return answer_parts.review_view([("memory", "partA"), ("feeling", "partB")], view)


def vote(**extra):
    fields = dict(period="", personal="none", life=[], answers=[], roles="aligned", grounded="present",
                  speech="ok", request="none", qualifier="", execution="", scene_id="", scene_span="")
    return {**fields, **extra}


def projected(schema, view, data):
    wire, _ = speech_wire.contract(schema, view, "policy")
    shape = response_format(SimpleNamespace(live_format="json_schema"), wire)["json_schema"]["schema"]
    for node in [shape, *shape.get("$defs", {}).values()]:
        assert node["additionalProperties"] is False
        assert node["required"] == list(node["properties"])
    assert list(shape["properties"])[0] == "period"
    response = wire.model_validate_json(json.dumps(data))
    return schema.model_validate(response.project(view), context=view)


@pytest.mark.parametrize("schema,extras", [
    (adjudication.SpeechAudit, {}), (oral.Audit, {"independent": False}),
    (PassiveCheck, {"passive": True, "coherent": False}),
])
def test_closed_wire_preserves_permissions_and_context(schema, extras):
    view = context()
    data = vote(**extras, period="history", request="recommend", execution="inspect@item",
                qualifier="owner", scene_id="item", scene_span="source")
    assert projected(schema, view, data) == schema.model_validate(data, context=view)
    for name in ("personal", "life"):
        with pytest.raises(ValidationError):
            projected(schema, view, {k: v for k, v in data.items() if k != name})


@pytest.mark.parametrize("personal,life,issue", [
    ("history", ["bio"], ""), ("history", ["unknown"], "life_source"),
    ("invented", [], "life_unsupported"), ("history", [], "life_missing"),
])
def test_history_still_requires_independent_valid_sources(personal, life, issue):
    view = context()
    data = vote(grounded="canon" if life else "present", personal=personal, life=life)
    result = projected(adjudication.SpeechAudit, view, data)
    assert result._life_error == issue
    assert result.speech == ("unsupported" if issue else "ok")
    assert result._authored is (not issue)


def test_mixed_review_keeps_nonoverlap_and_speaker_checks():
    view = compound()
    data = vote(grounded="memory", answers=["e8"], independent=True,
                answer_map={"q0": ["a0", "a1"], "q1": "a2"},
                voices={"e8": "player", "state": "yining>player"})
    result = projected(oral.Audit, view, data)
    assert result.answer_spans == ["alpha; beta", "gamma"] and result.roles == "aligned"
    data["voices"]["state"] = "player>yining"
    data["answer_map"]["q1"] = "a1"
    denied = projected(oral.Audit, view, data)
    assert denied.roles == "swapped" and denied.answer_spans == []
    del data["voices"]["e8"]
    with pytest.raises(ValidationError):
        projected(oral.Audit, view, data)


def test_unknown_protocol_or_untrusted_dynamic_key_uses_existing_decoder():
    class Extended(adjudication.SpeechAudit):
        other: str

    assert speech_wire.contract(Extended, context(), "policy") == (None, "policy")
    view = compound()
    view["question_ids"]["q0"] = ("other", "")
    assert speech_wire.contract(oral.Audit, view, "policy") == (None, "policy")
    view = compound()
    view["以寧草稿"]["refs"] = ["arbitrary"]
    assert speech_wire.contract(oral.Audit, view, "policy") == (None, "policy")


@pytest.mark.parametrize("format_name", ["json_schema", "json_object"])
def test_orchestrator_routes_one_vote_through_existing_validator(monkeypatch, format_name):
    from yining_agent import episode_flow

    monkeypatch.delenv("YINING_STREAM_REVIEWS", raising=False)
    calls = []

    async def complete(job):
        calls.append(job["response_format"]["type"])
        return json.dumps(vote(personal="invented", independent=True))

    judge = SimpleNamespace(model="offline", limit_field="max_tokens", effort="", _complete=complete,
                            live_format=format_name)
    review = episode_flow.review_reply(judge, context(), [], {}, opening=True)
    result = asyncio.run(review)
    assert result.speech == "unsupported" and result._life_error == "life_unsupported"
    assert calls == [format_name]
