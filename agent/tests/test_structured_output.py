"""Transport constraints never turn a server response into an approved action."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import RootModel, ValidationError

from yining_agent.contracts import Data
from yining_agent.model_request import request
from yining_agent.providers import ChatProvider
from yining_agent.review_stream import ReviewStream
from yining_agent.structured_output import response_format


class Citation(Data):
    index: int
    quote: str | None = None


class Answer(Data):
    text: str
    evidence: list[Citation]


def provider(**options):
    return ChatProvider("http://127.0.0.1/v1", "fixture", output="live", **options)


def test_format_is_per_endpoint_and_only_for_typed_requests(monkeypatch):
    monkeypatch.delenv("YINING_LIVE_FORMAT", raising=False)
    compatible = provider()
    monkeypatch.setenv("YINING_LIVE_FORMAT", "json_schema")
    strict = provider()
    default = {"type": "json_object"}
    assert response_format(compatible, Answer) == default
    assert response_format(provider(live_format="json_object"), Answer) == default
    assert response_format(strict, None) == default
    assert response_format(strict, Answer)["type"] == "json_schema"
    assert response_format(SimpleNamespace(), Answer) == response_format(strict, Answer)
    with pytest.raises(ValueError, match="Unknown live response format"):
        provider(live_format="unsupported")


def test_wire_schema_closes_definitions_without_changing_python_defaults():
    schema = response_format(provider(live_format="json_schema"), Answer)["json_schema"]
    assert schema["name"] == "Answer" and schema["strict"] is True
    spec = schema["schema"]
    assert spec["properties"]["evidence"]["items"] == {"$ref": "#/$defs/Citation"}
    assert spec["required"] == ["text", "evidence"] and spec["additionalProperties"] is False
    nested = spec["$defs"]["Citation"]
    assert nested["required"] == ["index", "quote"] and nested["additionalProperties"] is False
    assert nested["properties"]["quote"] == {"anyOf": [{"type": "string"}, {"type": "null"}]}
    assert Citation(index=0).quote is None
    assert Citation.model_json_schema()["required"] == ["index"]


def test_dynamic_keys_and_non_object_root_are_rejected_before_dispatch():
    class Map(Data):
        arbitrary_keys: dict[str, int]

    strict = provider(live_format="json_schema")
    for schema in (Map, RootModel[list[str]]):
        with pytest.raises(ValueError, match="Live JSON schema"):
            response_format(strict, schema)


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("mode", ["json_schema", "json_object"])
@pytest.mark.parametrize("status", [200, 400, 429])
def test_request_keeps_wire_format_and_does_not_replay_failures(stream, mode, status):
    sent = []
    # A gateway may claim to support strict decoding and still return a
    # malformed document. The business decoder must see the unmodified text.
    content = '{"text":"ok","evidence":"invalid"}'

    def handle(req):
        sent.append(json.loads(req.content))
        if status != 200:
            return httpx.Response(status)
        if stream:
            data = dict(choices=[dict(delta=dict(content=content), finish_reason="stop")])
            return httpx.Response(200, text="data: " + json.dumps(data) + "\n\n")
        return httpx.Response(200, json=dict(choices=[dict(message=dict(content=content))]))

    async def run():
        model = provider(live_format=mode)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            model._pool = client
            review = ReviewStream({"unused"}, None) if stream else None
            raw = await request(model, "JSON", {}, 90, review, schema=Answer, stage="speech_review")
            assert raw == content
            with pytest.raises(ValidationError):
                Answer.model_validate_json(raw)

    if status != 200:
        with pytest.raises(httpx.HTTPStatusError) as exc:
            asyncio.run(run())
        assert exc.value.response.status_code == status
    else:
        asyncio.run(run())
    assert len(sent) == 1 and sent[0].get("stream", False) == stream
    assert sent[0]["response_format"]["type"] == mode
    assert sent[0]["messages"][0]["content"] == "JSON"
