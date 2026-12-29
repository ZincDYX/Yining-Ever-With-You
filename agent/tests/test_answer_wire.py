import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from yining_agent import answer_plan as ap, answer_wire as wire
from yining_agent.question_evidence import Part, QuestionEvidence
from yining_agent.structured_output import response_format


def record(**updates):
    return {"subject": "第三人", "text": "你姨妈喜欢的铜管乐", "refs": ["e6"],
            "status": "memory", "standalone": True, **updates}


@pytest.mark.parametrize("size", range(1, 7))
def test_each_required_coordinate_survives_strict_transport(size):
    schema = wire.shape(size, check=True, alternatives=True)
    spec = response_format(SimpleNamespace(live_format="json_schema"), schema)
    fields = spec["json_schema"]["schema"]["required"]
    assert fields == ["intent", "whole", *(f"q{i}" for i in range(size))]
    payload = dict(whole=True, intent="只問舊事或感受")
    for i in range(size):
        payload[f"q{i}"] = record(alternative={"text": "", "refs": []})
    result = ap.Vote.model_validate(wire.project(schema(**payload), size))
    assert [v.q for v in result.items] == [f"q{i}" for i in range(size)]
    assert all(v.role == "other" for v in result.items)
    payload.pop("q0")
    with pytest.raises(ValidationError):
        schema(**payload)


@pytest.mark.parametrize("ok", [True, False])
def test_alternative_requires_one_fresh_check_without_the_prior_rationale(monkeypatch, ok):
    view = {"玩家原話": "我姨妈喜欢听什么？", "player_profile": {}, "character": {}, "state": {},
            "evidence": {"e6": {"subject": "玩家的姨妈", "value": "铜管乐"}},
            "以寧草稿": {"speech": "我姨妈爱听摇滚", "refs": [], "move": "speak"}}
    plan = QuestionEvidence((Part("memory", "我姨妈喜欢听什么", "我姨妈", "current", frozenset({"e6"})),))
    calls = []

    async def fake(model, prompt, data, limit, *, stage, schema, **kwargs):
        calls.append(stage)
        alternate = {"text": "你姨妈喜欢的铜管乐", "refs": ["e6"]}
        if len(calls) == 1:
            item = record(text="", refs=[], subject="不明", status="reject", standalone=False, alternative=alternate)
            return json.dumps(dict(intent="只問舊事或感受", whole=False, q0=item))
        assert "摇滚" not in str(data)
        assert data["以寧草稿"] == {"q0": alternate["text"]}
        return json.dumps(dict(intent="只問舊事或感受", whole=ok, q0=record()))

    async def run():
        trace = {}
        audit = await ap.review(None, plan, view, trace)
        assert not audit.independent and not audit.answers
        return await ap.recover(None, None, view, audit._checked, [0])

    monkeypatch.setattr(ap, "request", fake)
    result = asyncio.run(run())
    assert bool(result) == ok
    assert calls == ["speech_review", "speech_review"]
