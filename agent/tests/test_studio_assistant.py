"""Private drafting data and server-side authorization boundaries."""
import json
import sys
from threading import Thread

import httpx
import pytest

from yining_agent.contracts import ROOT

sys.path.insert(0, str(ROOT / "tools/story_studio"))
import assistant_tools as tools
import serve


@pytest.fixture
def studio(tmp_path, monkeypatch):
    events = []

    class Model:
        model = "test-model"
        url = "https://example.invalid/service/v1/chat/completions"

        async def _call(self, schema, instructions, data):
            events.append(data)
            if schema is tools.Revision:
                return tools.Revision(text="她喜歡畫畫。", question="")
            return tools.Review(
                conflicts=[tools.Conflict(first="age", quote="22", second="bio", other=quote,
                                          question="核对年龄") for quote in ("她今年23岁", "不曾寫過")],
                gaps=[tools.Gap(field=k, question="为何？") for k in ("invite", "secret")])

    model = Model()
    monkeypatch.setattr(tools, "provider", lambda: model)
    monkeypatch.setattr(tools, "HANDOFF", tmp_path / "private" / "draft.json")
    target = tmp_path / "story.json"
    book = {"format":"yining.canon.v1", "revision":4, "finals":{"age":"22", "bio":"她今年23岁。"}}
    target.write_text(json.dumps(book), encoding="utf-8")
    monkeypatch.setattr(serve, "TARGET", target)
    with serve.StudioServer(("127.0.0.1", 0), serve.Handler) as server:
        t = Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            with httpx.Client(base_url=url, trust_env=False, headers={
                    "Origin":url, "X-Yining-Editor":"1"}) as client:
                yield client, book, events
        finally:
            server.shutdown()
            t.join()


def test_model_review_reads_only_matching_project_edition(studio):
    c, book, events = studio
    info = c.post("/tools", json={}).json()
    assert set(info) == {"windows", "whisper", "host", "model", "connection"} and not events
    req = dict(edition=book, connection=info["connection"])
    stale = dict(book, revision=3)
    assert c.post("/review", json=dict(req, edition=stale)).status_code == 409
    assert c.post("/review", json=dict(req, connection="different")).status_code == 409
    assert not events
    response = c.post("/review", json=dict(req, draft="never")).json()
    assert events[0]["finals"] == book["finals"] and "never" not in str(events)
    assert len(response["conflicts"]) == 1 and response["conflicts"][0]["other"] == "她今年23岁"
    assert [x["field"] for x in response["gaps"]] == ["invite"]
    assert json.loads(serve.TARGET.read_bytes()) == book


def test_draft_selection_and_model_input_are_separate(studio):
    c, book, events = studio
    info = c.post("/tools", json={}).json()
    for key in ("secret", "free_123", "../untrusted"):
        assert c.post("/handoff", json={"fields":{key:"no"}}).status_code == 422
        assert c.post("/polish", json=dict(connection=info["connection"], field=key, text="no")).status_code == 422
    assert not tools.HANDOFF.exists() and not events
    result = c.post("/handoff", json=dict(fields={"day":"插畫家"}, dictation={"day":"never"}))
    assert result.json() == {"count":1}
    assert json.loads(tools.HANDOFF.read_bytes())["selected"] == {"day":"插畫家"}
    r = c.post("/polish", json=dict(connection=info["connection"], field="day", text="她画画",
                                    finals=book, private="never"))
    assert r.json()["text"] == "她喜歡畫畫。"
    assert events == [dict(field="day", text="她画画")]


def test_audio_and_editor_guards(studio, monkeypatch):
    c, _, events = studio
    for path in ["review", "dictate", "handoff", "polish", "tools"]:
        assert c.post("/"+path, json={}, headers={"Origin":"https://other.invalid"}).status_code == 403
    assert c.post("/dictate", json={"pcm":"NOT_AUDIO"}).status_code == 422
    monkeypatch.setattr(tools, "transcribe", lambda _, engine: {"text":"虛構對白"})
    assert c.post("/dictate", json={"pcm":"test"}).json()["text"] == "虛構對白"
    assert not events and not tools.HANDOFF.exists()
