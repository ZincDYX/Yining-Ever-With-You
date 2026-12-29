"""Inspect the actual independent source request, without calling a service."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from yining_agent import answer_parts, episode_flow, episodes, source_scope, speech_scope
from yining_agent.memory.subjects import OWNER_READING, OWNER_SCOPE
from yining_agent.review_contracts import QUESTION_PAIRS, QuestionWire, SourceWire, source_contract


@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("restricted", [False, True])
def test_source_channels_share_meaning_and_use_one_encoding(monkeypatch, strict, restricted):
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")
    seen = []

    async def complete(job):
        first = not seen
        seen.append(job)
        if first and restricted:
            return "{}"
        parts = [("memory", "u0"), ("feeling", "u1")]
        if strict:
            parts = [dict(kind=kind, span=span) for kind, span in parts]
            if first:
                for part, owner in zip(parts, ("我", "")):
                    part.update(owner=owner, period="current", domain="any", window="any")
        data = dict(question="other", questions=parts, event_domain="any", event_window="any")
        if first:
            data.update(owner="player", owner_words="我", subjects=["我"], items=[],
                        presentation="unspecified", veto_words="", disclosures=[], premise="", continuations=[])
        return json.dumps(data)

    judge = SimpleNamespace(model="fixture", limit_field="max_tokens", effort="", _complete=complete,
                            live_format="json_schema" if strict else "json_object")
    source = asyncio.run(episode_flow.read_source(judge, "我爱听哪类音乐？你现在心情怎么样？", {}))
    assert len(seen) == 1 + int(restricted)
    for index, job in enumerate(seen):
        prefix = source_scope.QUESTION_ONLY if index else source_scope.PROMPT
        wire, suffix = source_contract(restricted=bool(index), strict=strict)
        prompt = job["messages"][0]["content"]
        assert prompt == episodes.BOUNDARY + prefix + suffix
        assert prompt.count(answer_parts.QUESTION_SEMANTICS) == 1
        assert (OWNER_READING in prompt) == (index == 0)
        assert OWNER_SCOPE not in prompt
        assert (QUESTION_PAIRS in prompt) == (not strict)
        if strict:
            assert wire is (QuestionWire if index else SourceWire)
            assert job["response_format"]["json_schema"]["name"] == wire.__name__
            assert "[[" not in prompt
        else:
            assert wire is None and job["response_format"] == {"type": "json_object"}
        if index:
            assert not any(name in prompt for name in ("owner_words", "presentation", "disclosures", "continuations"))

    assert source.question == "other"
    assert source.questions == [("memory", "我爱听哪类音乐"), ("feeling", "你现在心情怎么样")]
    assert not source.disclosures
    if restricted:
        assert source.owner == "unclear" and source.presentation == "voice" and not source.targets
    else:
        assert source.owner == "player" and source.presentation == "unspecified"
        assert bool(source.targets) == strict


@pytest.mark.parametrize("schema", [QuestionWire, source_scope.QuestionScope])
def test_restricted_channel_rejects_capabilities(schema):
    with pytest.raises(ValidationError):
        schema.model_validate(dict(question="other", questions=[], owner="player",
                                   disclosures=["u0"], presentation="request_display"))


def test_compact_speech_review_keeps_pair_contract():
    assert speech_scope.SCOPE.count(QUESTION_PAIRS) == 1
    assert speech_scope.SCOPE.count(answer_parts.QUESTION_SEMANTICS) == 1
