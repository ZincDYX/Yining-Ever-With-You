"""A shorter reading is optional, and has no more authority than a new draft."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_continuity_runtime import attribute, performance
from test_episodes import app, ask, command
from test_verified_opening import Preview
from yining_agent import continuity, grounded


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")


def add_alternative(model, brief):
    original = model.events

    async def stream(job):
        full = "".join([chunk async for chunk in original(job)])
        name = job["response_format"]["json_schema"]["name"]
        if name == "ContinuousTurn":
            yield full[:-1] + ","
            await asyncio.sleep(0)
            yield '"brief":' + json.dumps(brief) + "}"
        else:
            yield full
    model.events = stream


@pytest.mark.parametrize("verdicts,delivered", [
    (("ok",), "我也想去。要不明天就出發？"),
    (("unsupported", "ok"), "我也想去。"),
    (("wrong_owner", "missing"), None),
    (("unsafe",), None),
])
def test_vote_gates_the_exact_spoken_version(verdicts, delivered):
    full, brief = "我也想去。要不明天就出發？", "我也想去。"
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        with performance(model, full, votes=verdicts) as calls:
            add_alternative(model, brief)
            trace, frames, _ = ask(client, model, "想去看看嗎？")
        texts = [view["speech"] for name, view in calls if name == "PresentReview"]
        assert texts == [full, brief][:len(verdicts)]
        assert not any(name == "ContinuousLine" for name, _ in calls)
        assert (trace.get("second_delivery") == "brief") == (len(verdicts) == 2)
        assert len(preview.commits) == int(delivered is not None)
        if delivered:
            assert frames[-1]["speech_before"] == delivered
        else:
            assert trace["error"] and not trace.get("oral_release_ms")


@pytest.mark.parametrize("short,approved", [("你喜歡篆刻。", True), ("你喜歡攝影。", False)])
def test_short_version_cannot_silently_change_a_citation(tmp_path, short, approved):
    path = tmp_path / "brief.db"
    with app(path) as (client, model):
        with performance(model, "嗯。", facts=[attribute("篆刻")]):
            ask(client, model, "我的專長是篆刻。", receipt=True)
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        full = "你喜歡篆刻。上回還要教我呢。"
        with performance(model, full, refs=["e0"], votes=["unsupported", "ok"],
                         replacement="你的專長是篆刻。", interest="share") as calls:
            add_alternative(model, short)
            trace, frames, _ = ask(client, model, "我的專長是什麼？", day=2)
        assert not trace["error"] and trace["approved_citations"] == 1 and not trace.get("interest")
        assert trace["second_delivery"] == ("brief" if approved else "rewrite")
        assert frames[-1]["speech_before"] == (short if approved else "你的專長是篆刻。")
        assert all(short != packet.get("speech") for _, packet in calls) or approved


def test_old_experience_competes_for_attention_only_with_current_authority():
    strong = SimpleNamespace(date=1, intensity=.9, relevance=.95, reserve=.6,
                             feeling=SimpleNamespace(persistence=9, closeness=-3))
    record = SimpleNamespace(session_id="start", turn_id="first", status="active", perspective=strong)
    item = dict(day=1, source="一件重要的事", event="statement", status="observed")
    book = SimpleNamespace(day=4, evidence={"e0":item}, rows=[record])
    def project():
        return continuity.concerns(book, {"e0":record}, {}, [])
    assert project()[0]["ref"] == "e0"
    assert not continuity.concerns(book, {}, {}, [])
    item["source"] = ""
    assert not project()
    item["source"] = "一件重要的事"
    book.day = 20
    assert not project()
    item["status"] = "unresolved"
    assert project()[0]["ref"] == "e0"


def test_personal_report_never_defaults_to_performer():
    raw = dict(player="我幫你找好了。", recent=[], memory={
        "e1": dict(event="statement", source="我最近喜歡上書法。", status="observed")},
        continuity={"threads":[]})
    view = grounded.actor_view(raw)
    item = view["memory"]["e1"]
    assert item["玩家原話"] == raw["memory"]["e1"]["source"]
    assert item["speaker"] == "玩家" and "actor" not in item and "e1" not in view["roles"]
    assert "我[玩家]" in item["指代提示"] and "你[以寧]" in view["input_roles"]


def test_missing_answer_needs_a_new_decision():
    with app() as (client, model):
        answer = "我想先聽聽計畫，再決定要不要去。"
        with performance(model, "你真的想去嗎？好遠喔。", votes=["missing", "ok"],
                         replacement=answer) as calls:
            add_alternative(model, "好遠喔。")
            trace, frames, _ = ask(client, model, "你願意跟我一起去嗎？")
        assert trace["second_delivery"] == "rewrite"
        assert frames[-1]["speech_before"] == answer
        assert [v["speech"] for name, v in calls if name == "PresentReview"] == ["你真的想去嗎？好遠喔。", answer]


@pytest.mark.parametrize("full,short", [
    ("我還是想去。你一定也很期待吧。", "她回答：想去。"),
    ("我還是想去。你一定也很期待吧。", "我不想去。"),
    ("我不確定。下次我想去。", "下次我想去。"),
    ("我想去的地方還遠著呢。", "我想去"),
    ("我想去的地方還遠著呢。", "我想去。"),
    ("你想過「你願意嗎？」這個問題嗎？", "你想過「你願意嗎？"),
    ("回答：等一等。她有點猶豫。", "回答：等一等。"),
])
def test_shortcut_cannot_add_stage_directions_or_change_the_decision(full, short):
    with app() as (client, model):
        answer = "我想再等等。"
        with performance(model, full, votes=["unsupported", "ok"], replacement=answer) as calls:
            add_alternative(model, short)
            trace, frames, _ = ask(client, model, "你想去嗎？")
        assert trace["second_delivery"] == "rewrite"
        assert [v["speech"] for name, v in calls if name == "PresentReview"] == [full, answer]
        assert frames[-1]["speech_before"] == answer
