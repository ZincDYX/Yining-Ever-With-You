"""Cross-turn invariants. The ASGI fixtures simulate the provider and client receipts."""
from datetime import timedelta
import json
from types import SimpleNamespace

import pytest

from test_api import feedback
from test_episodes import app, ask, memories
from yining_agent import adjudication, episodes
from yining_agent.memory import MemoryStore
from yining_agent.memory.context import directory
from yining_agent.memory.ledger import Assertion, apply, at
from yining_agent.working import WorkingSet


def request(number, text):
    return SimpleNamespace(profile_id="case", session_id="visit", date_number=1,
                           turn_id=f"t{number}", input=SimpleNamespace(text=text, source="text"))


def test_expiry_clears_old_dialogue_once_then_preserves_new_receipts():
    with app() as (client, model):
        store = client.app.state.core.store
        now = store.now()
        store.clock = lambda: now
        ask(client, model, "我今天選水。", facts=[("我", "飲料", "水", "temporary", "", "drink")],
            receipt=True, spoken="我去拿杯子。")
        now += timedelta(seconds=store.policy.temporary_seconds)
        memories(client)  # journal poll marks the preference expired before the turn
        ask(client, model, "週末去划船吧。", receipt=True, spoken="好啊，我想坐前面。")
        assert not model.packet["recent"]
        ask(client, model, "那我坐後面？")
        assert model.packet["recent"] == [
            dict(player="週末去划船吧。", yining="好啊，我想坐前面。", cut=False)]


def test_recent_turns_remain_a_contiguous_suffix_when_space_runs_out():
    work = WorkingSet()
    for i, text in enumerate(["短"] + [c * 360 for c in "甲乙丙丁戊己庚"]):
        req = request(i, text)
        work.view(req, expiry="yesterday")
        work.add(req, SimpleNamespace(speech_before=""), SimpleNamespace(replaces=False, mind=None))
    view, _ = work.view(req, expiry="yesterday")
    assert [item["player"][0] for item in view["recent"]] == list("乙丙丁戊己庚")
    assert [text[0] for text in view["earlier"]] == ["短", "甲"]
    replacement = request(10, "我之前說錯了")
    work.add(replacement, SimpleNamespace(speech_before=""), SimpleNamespace(replaces=True, mind=None))
    assert work.view(req, expiry="yesterday")[0]["recent"][0]["player"] == replacement.input.text
    assert not work.view(req, expiry="today")[0]["recent"]


@pytest.mark.parametrize("temporary_first", [False, True])
def test_open_property_keeps_overrides_separate_from_history_and_other_people(tmp_path, temporary_first):
    path = tmp_path / "memory.db"
    store = MemoryStore(path)
    properties = [("室友小棠", "圍巾顏色", "紫灰", "add"), ("室友小棠", "围巾颜色", "杏白", "temporary")]
    if temporary_first:
        properties.reverse()
    properties.append(("室友小時", "圍巾顏色", "金黃", "add"))
    with store.transaction() as db:
        for i, details in enumerate(properties):
            assert apply(store, db, request(i, " ".join(details[:3])), Assertion(*details), True) == "ADD"
        rows = store.context(db, "case")
        assert len({m.binding.slot for m in rows}) == 2
        temporary = next(m for m in rows if m.expires_at)
        # A legacy save can have a distinct random slot for its temporary override.
        legacy = temporary.model_copy(update={"binding": temporary.binding.model_copy(update={"slot": "old"})})
        old = [legacy if m.id == temporary.id else m for m in rows]
        for data in (rows, old):
            assert {m.entry.value for m in at(data, "current")} == {"杏白", "金黃"}
            assert {m.entry.value for m in at(data, "usual")} == {"紫灰", "金黃"}
            assert {m.entry.value for m in at(data, "history")} == {"紫灰", "金黃"}
        view = directory(db, "case", rows, "室友的圍巾呢？", 1, True, store.now())
        assert all(view.ambiguous("室友的圍巾呢？", r) for r in rows)
        assert not view.ambiguous("小棠那位室友的圍巾？", temporary)
        assert view.ambiguous("室友小時的圍巾呢？", temporary)
        assert apply(store, db, request(4, "室友的圍巾換成鐵灰"),
                     Assertion("室友", "圍巾顏色", "鐵灰", "update"), True) == "CLARIFY"
    store = MemoryStore(path, clock=lambda: temporary.expires_at)
    with store.transaction() as db:
        assert {m.entry.value for m in at(store.context(db, "case"), "current")} == {"紫灰", "金黃"}


def test_an_incidental_action_does_not_prove_a_conversation_was_heard():
    with app() as (client, model):
        ask(client, model, "晚點說說你的近況吧。", plan=["propose", "", "聊聊近況", "讀書時", 1])
        _, frames, req = ask(client, model, "一起看看第一本吧。", task="g0", action="inspect",
                             target="book_01", spoken="這幾天我在練琴。", plan=["pursue", "g0", "", "", 1])
        result = feedback(frames[-1])
        result.update(profile_id=req["profile_id"], session_id=req["session_id"])
        assert client.post("/v1/actions/results", json=result).json()["status"] == "succeeded"
        ask(client, model, "剛才你有說話嗎？")
        assert model.packet["continuity"]["opportunities"]["g0"]["progress"] == "interrupted"


def test_deep_profile_keeps_a_direct_hit_its_baseline_and_first_version(tmp_path):
    store = MemoryStore(tmp_path / "deep.db")
    with store.transaction() as db:
        for i, value in enumerate(["深灰", "梅紫", "淺黃", "石青", "琥珀"]):
            op = "add" if not i else "temporary" if i == 4 else "update"
            result = apply(store, db, request(i, f"我的顏料是{value}"), Assertion("我", "顏料", value, op), True)
            assert result in {"UPDATE", "ADD"}
        for i in range(45):
            assert apply(store, db, request(i + 5, f"盆栽{i}有綠葉"),
                         Assertion(f"盆栽{i}", "葉片", "綠色", "add"), True) == "ADD"
        view = directory(db, "case", store.context(db, "case"), "梅紫顏料後來換了嗎", 2, True, store.now())
        assert len(view.handles) == 36
        for period, value in [("current", "琥珀"), ("usual", "石青"), ("former", "淺黃"), ("first", "深灰")]:
            assert [r.entry.value for r in view.eligible(period, 0).values() if r.entry.subject_id == "player"] == [value]
        assert "梅紫" in {r.entry.value for r in view.eligible("history", 0).values()}


@pytest.mark.parametrize("first_issue", ["premature", "missing"])
def test_repair_does_not_reduce_a_two_part_question_to_the_first_agreed_fact(first_issue):
    with app() as (client, model):
        ask(client, model, "我喜歡紅茶。", facts=[("我", "飲料", "紅茶", "add", "", "drink")])
        ask(client, model, "我用紫色信封。", facts=[("我", "信封", "紫色", "add", "")])
        generate, complete = model.events, model._complete
        actor_windows, review_windows = [], []

        async def staged_actor(job):
            if job["messages"][0]["content"].startswith(episodes.SPEAK):
                evidence = json.loads(job["messages"][-1]["content"])["evidence"]
                actor_windows.append(set(evidence))
                # Initial draft overlooks one fact. The rewrite uses everything
                # the runtime actually supplies, without inventing missing values.
                refs = list(evidence) if len(actor_windows) > 1 else ["e0"]
                words = "、".join(evidence[key]["value"] for key in refs)
                model.line.update(speech=words + "。", refs=refs)
            async for chunk in generate(job):
                yield chunk

        async def staged_review(job):
            raw = await complete(job)
            if not job["messages"][0]["content"].startswith(episodes.BOUNDARY + adjudication.SPEECH):
                return raw
            evidence = json.loads(job["messages"][-1]["content"])["evidence"]
            review_windows.append(set(evidence))
            first = len(review_windows) == 1
            return json.dumps(dict(json.loads(raw), speech=first_issue if first else "ok",
                                   answers=["e0"] if first else list(evidence)))

        model.events, model._complete = staged_actor, staged_review
        trace, frames, _ = ask(client, model, "我喜歡什麼飲料，信封是什麼顏色？", who="question",
                               grounded="memory", recall=True, update={"select": ["e0", "e1"]})
        assert not trace["error"] and trace["repairs"] == 1
        assert actor_windows == review_windows == [{"e0", "e1"}, {"e0", "e1"}]
        assert len(frames[-1]["memory_refs"]) == 2
        assert all(value in frames[-1]["speech_before"] for value in ("紅茶", "紫色"))
