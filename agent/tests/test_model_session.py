"""Loopback Chat Completions protocol tests, no paid or external calls."""
import asyncio
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from yining_agent.contracts import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import model_session as local


@pytest.fixture
def fake_model():
    requests = []

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            assert self.headers["Authorization"] == "Bearer synthetic-only"
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = json.loads(payload["messages"][1]["content"])
            requests.append((payload, prompt))
            if "cited" in prompt:
                item = {"verdict":"ok"}
            elif "proposed" not in prompt:
                item = dict(speaker="question", event="none", confidence=.98, quote="", operation="none",
                            preference="", note="none", search="喜歡的飲品", historical=False, target="", action="none")
            elif prompt["evidence"]:
                assert "烏龍茶" in prompt["evidence"][0]["content"]
                item = dict(accept=True, speech="那杯烏龍茶，合你的口味吧。", refs=["m0"])
            else:
                item = dict(accept=True, speech="你平常愛喝什麼？")
                if payload.get("response_format", {}).get("type") != "json_schema":
                    item["refs"] = []
            value = json.dumps(item, ensure_ascii=False)
            if "response_format" not in payload:
                value = "```json\n" + value + "\n```"
            data = json.dumps({"choices":[{"message":{"content":value},"finish_reason":"stop"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as server:
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1", requests
        finally:
            server.shutdown()
            t.join()


@pytest.mark.parametrize("mode", ["json_schema", "json_object", "text"])
def test_probe_wire_format(fake_model, mode):
    url, calls = fake_model
    provider = local.ChatProvider(url, "test-model", "synthetic-only", output=mode, legacy_limit=mode=="text")
    ok, status = asyncio.run(local.probe(provider))
    assert ok and "正确引用" in status
    assert len(calls) == 3
    assert ("max_tokens" if mode=="text" else "max_completion_tokens") in calls[0][0]
    assert calls[0][0].get("response_format", {}).get("type", "text") == mode
    assert "synthetic-only" not in str(calls) + status
    if mode == "json_schema":
        schema = calls[1][0]["response_format"]["json_schema"]["schema"]
        assert schema["properties"]["refs"]["items"]["enum"] == ["m0"]


def test_local_agent_to_loopback_model(tmp_path, fake_model, monkeypatch):
    # Exercise the no-handles grammar independently of the checked-in story edition.
    from yining_agent import api, story
    empty = story.StoryBook(format="yining.canon.v1", revision=0, finals={})
    monkeypatch.setattr(api, "parse_content", lambda _: (empty, *story.compile_book(empty)))
    url, calls = fake_model
    service = local.Session(local.ChatProvider(url, "test", "synthetic-only", output="json_schema"),
                            tmp_path/"chat.db", port=0)
    service.start()
    try:
        port = service.server.servers[0].sockets[0].getsockname()[1]
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as c:
            assert c.get("/health").json()["provider"] == "chat:test"
            req = json.loads((ROOT/"protocols/turn.json").read_bytes())
            req["input"] = dict(text="我适合喝哪一种？", source="asr", confidence=.96)
            plan = c.post("/v1/turns",json=req).json()
            assert plan["provider"] == "chat:test" and "平常" in plan["speech_before"]
            trace = c.get("/v1/trace/turn_01?profile_id=fixture").json()
            assert trace["phase"] == "done" and len(calls) == 3
            schema = calls[1][0]["response_format"]["json_schema"]["schema"]
            assert "refs" not in schema["properties"] and "refs" not in schema["required"]
            assert "synthetic-only" not in str(trace)
    finally:
        service.stop()
    assert not service.thread.is_alive()
    raw = (tmp_path/"chat.db").read_bytes()
    assert b"synthetic-only" not in raw and "我适合喝哪一种".encode() not in raw


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI")
def test_credential_roundtrip_and_integrity(monkeypatch, tmp_path):
    monkeypatch.setattr(local, "PROFILE", tmp_path/"config.dpapi")
    config = dict(url="https://example.invalid", key="synthetic-only")
    local.save(config)
    raw = local.PROFILE.read_bytes()
    assert b"synthetic-only" not in raw and local.load() == config
    local.PROFILE.write_bytes(raw[:-2])
    with pytest.raises(OSError):
        local.load()


def test_local_turn_status_never_displays_dialogue_and_does_not_create_a_save(tmp_path):
    import sqlite3
    from contextlib import closing
    import model_window

    path = tmp_path / "存档.db"
    assert model_window.latest_turn(path) == (None, "") and not path.exists()
    trace = dict(flow="episodes", source="asr", claims=["unbound", "consent", "confirmed"],
                 fact_results=["UPDATE"], error="review_missing", confirmed_input=True, player="私人原话")
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE turns(turn TEXT, status TEXT, trace TEXT)")
        db.execute("INSERT INTO turns VALUES('turn1','done',?)", (json.dumps(trace),))
        db.commit()
    turn, text = model_window.latest_turn(path)
    assert turn == "turn1" and "私人原话" not in text
    assert all(s in text for s in ("更新", "未授权", "保留已确认输入", "未找到原文"))
    assert not model_window.fact_status({**trace, "source": "ambient"})
