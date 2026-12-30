"""The attachable report must be safe even when a provider or store misbehaves."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from test_episodes import app, ask, state
from yining_agent.contracts import ROOT
from yining_agent.providers import ChatProvider


@pytest.fixture
def diag(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import diagnostics
    monkeypatch.setattr(diagnostics.local, "ROOT", tmp_path)
    return diagnostics


def test_player_timing_receipt_cannot_cross_sessions_or_overwrite_results(tmp_path, diag):
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    with app(runtime / "chat.sqlite3") as (client, model):
        _, _, req = ask(client, model, "我是虚构的私密姓名。")
        before = state(client)
        data = dict(profile_id="case", session_id="session", turn_id=req["turn_id"],
                    queue_ms=10, reaction_ms=1234, subtitle_ms=5000, playback_ms=5432,
                    complete_ms=7000, recognition_ms=-1, interrupted=False)
        url = "/v1/client-timings"
        for field in ("turn_id", "profile_id", "session_id"):
            assert not client.post(url, json={**data, field: "other"}).json()["accepted"]
        for change in ({"subtitle_ms": "100"}, {"queue_ms": -5}, {"text": "private"}):
            assert client.post(url, json={**data, **change}).status_code == 422
        assert client.post(url, json=data).json()["accepted"]
        assert client.post(url, json=dict(data, playback_ms=12000)).json()["accepted"]
        assert before == state(client)
        message = diag.export_recent()
        assert "字幕 5.00 秒" in message and "播放 5.43 秒" in message
        raw = next((runtime / "diagnostics").glob("*.json")).read_text(encoding="utf8")
        assert req["turn_id"] not in raw and "私密" not in raw and "session" not in raw
        result = json.loads(raw)["recent"][0]
        assert result["unity"]["playback_ms"] == 5432
        assert "recognition_ms" not in result["unity"]
        assert result["flow"] == "episodes"
        assert result["timings"]["budget_ms"] == 18000


def test_merge_only_five_recent_user_turns_without_identifiers_or_raw_fields(tmp_path, diag):
    runtime = tmp_path / "runtime"
    slots = runtime / "player-saves"
    slots.mkdir(parents=True)
    private = "FAKE-PRIVATE-VALUE"
    for i, file in enumerate((runtime / "local.sqlite3", slots / "visit-20261228_160000_121212.sqlite3")):
        with sqlite3.connect(file) as db:
            db.execute("CREATE TABLE turns(started REAL,trace TEXT)")
            for n in range(6):
                value = 2 * n + i
                trace = dict(source="asr" if n < 5 else "ambient", error=private, provider=private,
                             review_rescue="idle" if i else private, review_transport="buffered" if i else private,
                             elapsed_ms=value, state_update_ms=private, output=private,
                             reference_issues=[{"issue": "time", "detail": private}, {"issue": private}],
                             model_calls={private: {"calls": 3}, "source": {"calls": 2, "failed": private}},
                             client={"subtitle_ms": 123, "playback_ms": -1, "notes": private},
                             invalid_judgment=True, speech_review_timeout_retry=True)
                db.execute("INSERT INTO turns VALUES (?,?)", (value, json.dumps(trace)))
    (runtime / "chat.sqlite3").write_text(private)
    diag.export_recent()
    raw = next((runtime / "diagnostics").glob("*.json")).read_text(encoding="utf8")
    assert private not in raw and "20261228_160000" not in raw
    report = json.loads(raw)
    assert [t["timings"]["elapsed_ms"] for t in report["recent"]] == [9, 8, 7, 6, 5]
    assert report["recent"][0]["model_calls"] == {"source": {"calls": 2}}
    assert report["recent"][0]["review_rescue"] == "idle"
    assert report["recent"][0]["review_transport"] == "buffered"
    assert "review_rescue" not in report["recent"][1] and "review_transport" not in report["recent"][1]
    assert "speech_review_timeout_retry" in report["recent"][0]["flags"]
    assert "review_time" in report["recent"][0]["flags"]
    assert report["unreadable_saves"] == 1


def test_untrusted_config_and_exception_are_never_written(tmp_path, diag, monkeypatch):
    provider = ChatProvider("https://sensitive.invalid/v1", "private-model", "private-pass", output="json_object")
    def fail(*args, **kwargs):
        raise OSError("private-pass sensitive.invalid")
    monkeypatch.setattr(diag.checks, "devices", fail)
    service = SimpleNamespace(model=fail)
    text = diag.run(service, provider, None, diag.qing.SILENT, False, lambda _: None)
    raw = next((tmp_path / "runtime/diagnostics").glob("*.json")).read_text(encoding="utf8")
    for secret in ("sensitive.invalid", "private-pass", "private-model", str(tmp_path)):
        assert secret not in raw + text
    report = json.loads(raw)
    assert report["configuration"]["flow"] == "classic" and report["configuration"]["budget_ms"] == 42000
    assert report["checks"]["model"]["status"] == "未通过"
    assert report["checks"]["voice"]["status"] == "未启用"


def test_probe_only_exports_whitelisted_durations(tmp_path, diag, monkeypatch):
    provider = ChatProvider("https://api.deepseek.com/v1", "custom-name", "private-value", output="live")
    async def probe(model, *, on_trace):
        on_trace(dict(elapsed_ms=3240, error="", response="hidden", claims=["hidden"],
                      model_calls={"source": {"calls": 1, "total_ms": 1400, "speech": "hidden"}}))
        return True, "hidden"
    monkeypatch.setattr(diag.local, "probe", probe)
    diag.run(SimpleNamespace(model=lambda _: None), provider, None, diag.qing.SILENT, False, lambda _: None)
    raw = next((tmp_path / "runtime/diagnostics").glob("*.json")).read_text(encoding="utf8")
    assert "hidden" not in raw and "custom-name" not in raw
    data = json.loads(raw)
    assert data["probe"]["model_calls"] == {"source": {"calls": 1, "total_ms": 1400}}
    assert data["configuration"]["effort"] == "disabled" and data["configuration"]["flow"] == "episodes"
    assert data["checks"]["model"]["recall_passed"]
