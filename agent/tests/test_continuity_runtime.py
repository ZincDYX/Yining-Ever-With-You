"""Offline strict model, real streaming API, delivery receipts and save files."""
import asyncio
from contextlib import contextmanager
import json

import pytest

from test_episodes import app, ask, command, memories, state
from test_initiative_continuity import observe
from test_verified_opening import Preview
from yining_agent import continuity


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")


def attribute(value, **changes):
    return dict(subject="我", kind="property", attribute="專長", value=value, quote="u0",
                operation="add", antecedent="") | changes


def test_associations_use_live_individual_properties_and_the_players_side():
    evidence = {
        "e1": dict(subject="我", attribute="衣服顏色", value="杏黃"),
        "e2": dict(subject="姐姐", attribute="專長", value="編織", source="我的衣服顏色是杏黃，姐姐擅長編織。"),
        "e3": dict(subject="我", attribute="衣服顏色", value="湖藍", status="superseded"),
        "e4": dict(subject="我", attribute="茶葉", value="烏龍"),
    }
    current = ["e1", "e2", "e4"]
    # An overlapping raw quote on a sibling cannot nominate it.
    assert continuity.associations(evidence, current, "我在挑衣服。", "", []) == ["e1"]
    assert continuity.associations(evidence, current, "那个呢？", "我想看点编织的东西。", ["茶葉罐"]) == ["e4", "e2"]
    assert not continuity.associations(evidence, current, "湖藍", "", [])


def test_verified_space_overrides_sensor_changes_and_a_finished_offer():
    feedback = dict(last_spoken=dict(delivery="delivered", later_inputs=[]), changed=["focus"])
    assert continuity.choices(feedback) == "open"
    assert continuity.choices(dict(feedback, space_requested=True)) == "space"


@contextmanager
def performance(model, speech, *, facts=(), affect=None, refs=(), interest="none", votes=("ok",),
                replacement=None, queue=None, delay=0):
    original = model.events, model._complete
    model.live_format = "json_schema"
    calls = []
    verdicts = iter(votes)

    async def reply(job):
        schema = job["response_format"]["json_schema"]
        name = schema["name"]
        view = json.loads(job["messages"][-1]["content"])
        calls.append((name, view))
        if queue:
            async with queue:
                await asyncio.sleep(delay if name in ("PersonalRecords", "Observations") else .001)
        if name == "PersonalRecords":
            return dict(facts=list(facts))
        if name == "Observations":
            return dict(affect=affect)
        if name == "RevisionCheck":
            return dict(supported=[True])
        if name in ("ContinuousTurn", "ContinuousLine", "Turn"):
            line = dict(face="relaxed", aim="逗他一下", kind="memory" if refs else "now", refs=list(refs),
                        speech=speech, tone="gentle", strength=.55, gaze="player", gesture="nod",
                        speaking_face="happy", interest=interest)
            if name == "Turn":
                line.pop("interest")
                line.pop("aim")
            elif name == "ContinuousLine":
                return dict(line, speech=replacement)
            else:
                fields = schema["schema"]["$defs"]["ContinuousLine"]["required"]
                assert fields == list(line)
            return dict(line=line)
        basis = "cited" if view["evidence"] else "present"
        verdict = next(verdicts)
        if name in ("CompactReview", "PresentReview"):
            return dict(verdict=basis if verdict == "ok" else verdict)
        assert name in ("Review", "ImmediateReview")
        return dict(verdict=verdict, basis=basis)

    async def complete(job):
        return json.dumps(await reply(job), ensure_ascii=False)

    async def stream(job):
        raw = await complete(job)
        for i in range(0, len(raw), 9):
            yield raw[i:i + 9]
            await asyncio.sleep(0)

    model.events, model._complete = stream, complete
    try:
        yield calls
    finally:
        model.events, model._complete = original


@pytest.mark.parametrize("delivered", [True, False])
@pytest.mark.parametrize("topic", ["手風琴", "版畫", "花式滑冰"])
def test_interest_needs_delivery_live_evidence_and_is_consumed_only_when_heard(tmp_path, delivered, topic):
    path = tmp_path / "visits.sqlite"
    with app(path) as (client, model):
        with performance(model, "我有點好奇。", facts=[attribute(topic)], interest="curious"):
            trace, _, _ = ask(client, model, f"我的專長是{topic}。", receipt=delivered)
        assert not trace["error"] and trace["interest"]["wish"] == "curious"
        assert trace["input_receipt"]["written"] == 1
        command(client, 1, "end")
    with app(path, 2) as (client, model):
        trace, _, _ = observe(client, model, day=2, move="watch")
        assert not trace["error"]
        choice = model.actor_input["continuity"]
        assert choice["threads"] == ([dict(ref="e0", wish="curious", since=1)] if delivered else [])
        assert model.actor_input["evidence"]["e0"]["value"] == topic
        assert trace["open_interests"] == int(delivered)
        with performance(model, "我很想看看。") as calls:
            trace, _, _ = ask(client, model, "妳想看嗎？", day=2)
        assert not trace["error"]
        actor = dict(calls)["ContinuousTurn"]
        assert actor["continuity"]["threads"] == choice["threads"]
        assert not any("interest" in packet for _, packet in calls)
        assert "repair" not in actor["character"]["life"]
        assert "continuity" not in dict(calls)["Observations"]
        trace, _, _ = observe(client, model, day=2, move="offer", spoken=f"你說的{topic}，我想多聽一點。",
                              refs=["e0"], grounded="memory", receipt=True)
        assert not trace["error"] and trace["retrieved"]
        paused, frames, _ = observe(client, model, day=2)
        assert paused["initiative_pause"] == "await_player" and paused["open_interests"] == 0
        assert not frames[-1]["speech_before"] and frames[-1]["initiative"] == "wait"
        assert not frames[-1]["actions"] and not paused["error"]
        command(client, 2, "end")
    with app(path, 3) as (client, model):
        trace, _, _ = observe(client, model, day=3)
        assert not trace["error"] and not model.actor_input["continuity"]["threads"]


@pytest.mark.parametrize("notes,replaced", [(False, False), (True, True)])
def test_private_or_vetoed_interest_cannot_survive(notes, replaced):
    with app(notes=notes) as (client, model):
        with performance(model, "我好奇啊。", facts=[attribute("織布")], interest="share",
                         replacement="有意思。", votes=("unsupported", "ok") if replaced else ("ok",)):
            trace, _, _ = ask(client, model, "我的專長是織布。", receipt=True)
        assert not trace["error"] and "interest" not in trace
        assert trace["repairs"] == int(replaced)
        trace, _, _ = observe(client, model)
        assert trace["open_interests"] == 0


def test_correction_cannot_retarget_a_wish_to_another_value():
    with app() as (client, model):
        with performance(model, "真的呀。", facts=[attribute("攀岩")], interest="curious"):
            trace, _, _ = ask(client, model, "我的專長是攀岩。", receipt=True)
        assert trace["interest"]
        with performance(model, "那我要重新認識你了。", facts=[attribute("射箭", quote="u1", operation="correct:e0")]):
            trace, _, _ = ask(client, model, "我剛才說錯了，我的專長是射箭。", receipt=True)
        assert trace["open_interests"] == 1 and trace["input_receipt"]["written"] == 1
        trace, _, _ = observe(client, model)
        assert not trace["open_interests"]
        assert "攀岩" not in str(model.actor_input)


@pytest.mark.parametrize("complete", [True, False, None])
def test_unsolicited_speech_gives_player_the_floor_without_polling_the_model(complete):
    with app() as (client, model):
        text = "要過來坐嗎？"
        trace, _, req = observe(client, model, move="offer", spoken=text)
        assert not trace["error"]
        if complete is not None:
            ack = dict(profile_id="case", session_id="session", turn_id=req["turn_id"],
                       complete=complete, characters=len(text) if complete else 0)
            assert client.post("/v1/presentation", json=ack).json()["accepted"]
        before, previous = memories(client), model.requests
        for _ in range(3):
            paused, frames, _ = observe(client, model, move="offer", spoken="我再問一次。")
            assert not paused["error"] and not frames[-1]["speech_before"]
            assert paused["initiative_pause"] == ("playing" if complete is None else "await_player")
        assert model.requests == previous and memories(client) == before
        if complete is not None:
            with performance(model, "好。"):
                ask(client, model, "等我一下。", receipt=True)
            resumed, _, _ = observe(client, model, move="watch")
            assert "initiative_pause" not in resumed and model.requests > previous


def test_attributed_statement_and_feeling_reach_both_actors_without_relationship_debt(tmp_path):
    path = tmp_path / "relationship.sqlite"
    phrase = "我對下個月要不要搬家還在猶豫。"
    affect = dict(scope="direct", event="uncertainty", quote="player", confidence=.98,
                  target="", same_day=False, reliability=0,
                  appraisal=dict(relevance=7, valence=-2, certainty=8, agency=4, coping=6,
                                 intensity=5, threat=0, reserve=5),
                  feeling=dict(joy=0, anger=0, sadness=1, anxiety=3, calmness=-2,
                               persistence=7, closeness=-2, relief=0))
    with app(path) as (client, model):
        trust = state(client)["relationship"]["trust"]
        with performance(model, "我有點捨不得。", affect=affect, interest="reconnect"):
            trace, _, _ = ask(client, model, phrase, receipt=True)
        assert not trace["error"] and trace["input_receipt"]["affect_recorded"]
        command(client, 1, "end")
    with app(path, 2) as (client, model):
        with performance(model, "你說還在猶豫搬不搬，我有點在意。", refs=["e0"]) as calls:
            trace, _, _ = ask(client, model, "上次臨走時我說了什麼？", day=2)
        actor = dict(calls)["ContinuousTurn"]
        assert not trace["error"] and trace["approved_citations"] == 1
        assert actor["memory"]["e0"]["玩家原話"] == phrase
        assert actor["relationship"][0]["shift"]["anxiety"] == 3
        assert actor["continuity"]["attention"]["statements"] == ["e0"]
        assert actor["continuity"]["threads"] == [dict(ref="e0", wish="reconnect", since=1)]
        assert state(client)["relationship"]["trust"] == trust
        observe(client, model, day=2)
        view = model.actor_input["continuity"]
        assert view["threads"] == actor["continuity"]["threads"]
        assert not view["next_step"]["threads"]["open"]


@pytest.mark.parametrize("local", [True, False])
def test_release_survives_slow_background_readers_and_uses_one_vote(local, monkeypatch):
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "1")
    with app() as (client, model):
        model.loopback = local
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        with performance(model, "好想去走走。", facts=[attribute("攝影")], interest="share",
                         queue=asyncio.Semaphore(1 if local else 6), delay=.08) as calls:
            trace, frames, _ = ask(client, model, "我的專長是攝影。", receipt=True)
        assert not trace["error"] and trace["input_receipt"]["written"] == 1
        assert trace["review_path"] == "continuity" and len(calls) == 4
        assert len(preview.commits) == 1 and frames[-1] == frames[-2]
        assert trace["oral_release_ms"] < trace["input_ready_ms"]
        if local:
            assert [name for name, _ in calls[:2]] == ["ContinuousTurn", "PresentReview"]
            assert trace["oral_release_ms"] <= trace["readings_started_ms"]
        else:
            assert trace["readings_started_ms"] <= trace["oral_release_ms"]
        assert "interest" not in str(frames)


@pytest.mark.parametrize("runtime", ["grounded", "continuity"])
def test_one_worker_queue_order(runtime, monkeypatch):
    """Print reproducible synthetic queue timings with pytest -s. No audio or live model."""
    monkeypatch.setenv("YINING_AGENT_RUNTIME", runtime)
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "1")
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        client.app.state.core.preview = Preview()
        with performance(model, "好想去走走。", queue=asyncio.Semaphore(1), delay=.08) as calls:
            trace, frames, _ = ask(client, model, "我來了。", receipt=True)
        names = [name for name, _ in calls]
        assert frames[-1] == frames[-2] and not trace["error"]
        assert names.index("PresentReview" if runtime == "continuity" else "ImmediateReview") == (
            1 if runtime == "continuity" else 3)
        print(runtime, "synthetic release ms", trace["oral_release_ms"], "turn ms", trace["elapsed_ms"])
