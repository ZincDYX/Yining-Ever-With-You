"""Run the HTTP endpoint with a split model stream and a silent local voice."""
import asyncio
from concurrent.futures import Future
import json

import pytest

from test_episodes import app, ask, command, memories
from test_turn_proposal import plain
from yining_agent import episodes, oral, reactions, speech_scope
from yining_agent.preview import SpeechPreview


class Preview(SpeechPreview):
    """Retain actual text/style ticket checks. Only synthesis is simulated."""
    def __init__(self):
        super().__init__()
        self.started = []
        self.commits = []
        self.approval = asyncio.Event()

    def _schedule(self, body):
        self.started.append(body.text)
        ready = Future()
        ready.set_result((b"", iter(())))
        return ready, ready

    def commit(self, ticket, plan):
        super().commit(ticket, plan)
        self.commits.append(plan)
        if self.approved:
            self.approval.set()


def split(client, model, *, wait_for_commit, approve=True, damaged=False, override=None, spans=()):
    client.headers["X-Yining-Reaction"] = "1"
    preview = client.app.state.core.preview = Preview()
    complete, stream = model._complete, model.events
    model.early = []
    model.sent = []
    reviewed = asyncio.Event()
    tail = asyncio.Event()
    sent = asyncio.Event()
    stack = client.app.middleware_stack

    async def observe(scope, receive, send):
        # TestClient buffers streams. Observe the ASGI boundary before buffering.
        async def capture(message):
            await send(message)
            if (scope.get("path") == "/v1/turns" and not tail.is_set()
                    and message["type"] == "http.response.body" and message.get("body")):
                model.sent.append(json.loads(message["body"]))
                sent.set()
        await stack(scope, receive, capture)

    client.app.middleware_stack = observe

    async def review(job):
        data = await complete(job)
        if any(instruction in job["messages"][0]["content"] for instruction in (oral.REVIEW, speech_scope.SCOPE)):
            if override:
                # The actor's changed header is already known before approval.
                await asyncio.wait_for(tail.wait(), 1)
            reviewed.set()
            vote = dict(json.loads(data), independent=approve, answer_spans=list(spans))
            if speech_scope.SCOPE in job["messages"][0]["content"]:
                raw = getattr(model, "source_vote", {})
                vote.update(owner="unclear", questions=[], disclosures=[])
                vote.update({k: v for k, v in raw.items() if k != "presentation"})
                if raw.get("presentation") == "show":
                    return json.dumps({"defer": True})
            return json.dumps(vote)
        return data

    async def events(job):
        if not job["messages"][0]["content"].startswith(episodes.READ):
            async for part in stream(job):
                yield part
            return
        row = json.loads(await complete(job))
        header = dict(period="current", hide=0)
        for field in ("who", "event", "recall", "select", "action", "target", "delivery"):
            header[field] = row.pop(field)
        header["independent"] = True
        yield json.dumps(header)[:-1] + ","
        try:
            if wait_for_commit and not tail.is_set():
                await asyncio.wait_for(asyncio.gather(preview.approval.wait(), sent.wait()), 1.5)
            elif not override:
                await asyncio.wait_for(reviewed.wait(), 1)
        except asyncio.TimeoutError:
            # Always release the writer and report the trace on the test side.
            pass
        model.early.append(reactions.published())
        tail.set()
        yield "}" if damaged else json.dumps({**row, **(override or {})})[1:]

    model._complete, model.events = review, events
    return preview


def assert_published(trace, frames, model, preview, speech):
    assert model.early[0] is not None, json.dumps(trace)
    first = model.early[0]
    assert first.speech_before == speech and not first.actions
    assert model.sent == frames[:1]
    assert frames == [first.model_dump(mode="json")] * 2
    assert trace["oral_finalized"]
    assert preview.commits == [first] and preview.approval.is_set()
    assert preview.started == [speech]


def test_whole_utterance_starts_before_state_generation_and_replay_reuses_commit():
    with app() as (client, model):
        preview = split(client, model, wait_for_commit=True)
        speech = "我也想再坐一下。陪我聊聊天吧。"
        trace, frames, req = ask(client, model, "今天好放鬆。", spoken=speech, update=plain(speech))
        assert_published(trace, frames, model, preview, speech)
        assert trace["confirmed_input"] and not trace["error"]
        reply = client.post("/v1/turns", json=req, headers={"Accept": "application/x-ndjson"})
        assert list(map(json.loads, reply.text.splitlines())) == frames
        assert len(preview.commits) == 1 and preview.started == [speech]


@pytest.mark.parametrize("override", [None, {"independent": False}, {"period": "former"}])
def test_withheld_clearance_or_changed_header_prevents_publication(override):
    with app() as (client, model):
        preview = split(client, model, wait_for_commit=False, approve=bool(override), override=override)
        speech = "那就一起坐一會兒吧。"
        trace, frames, _ = ask(client, model, "今天好安靜。", spoken=speech, update=plain(speech))
        assert not trace.get("oral_finalized") and not model.sent and not any(model.early)
        if override:
            assert trace.get("oral_conflict")
        assert frames[-1]["speech_before"] == speech and not trace["error"]
        assert len(preview.commits) == 1


def test_damaged_state_tail_cannot_retract_or_replace_a_published_utterance():
    with app() as (client, model):
        preview = split(client, model, wait_for_commit=True, damaged=True)
        speech = "我有點想再坐一下。"
        trace, frames, _ = ask(client, model, "我先坐一會兒。", spoken="換掉這一句。", update=plain(speech))
        assert_published(trace, frames, model, preview, speech)
        assert trace["state_error"] and not model.requests
        assert not memories(client)


@pytest.mark.parametrize("owner", ["我", "我同學"])
def test_only_confirmed_memory_of_the_requested_person_can_be_spoken_early(owner):
    with app() as (client, model):
        trace, _, _ = ask(client, model, f"{owner}選了淺橙色。",
                          facts=[(owner, "顏色", "淺橙色", "add", "")],
                          who="self" if owner == "我" else "other")
        assert trace["fact_results"] == ["ADD"]
        allowed = owner == "我"
        preview = split(client, model, wait_for_commit=allowed, spans=["淺橙色"])
        model.source_vote = dict(owner="player", owner_words="我", presentation="voice",
                                 questions=[["memory", "u0"]])
        speech = "你選了淺橙色。"
        update = plain(speech)
        update["delivery"]["refs"] = ["e0"]
        trace, frames, _ = ask(client, model, "我選了什麼顏色？", spoken=speech, update=update,
                               grounded="memory", who="question", recall=True, refs=["e0"])
        if allowed:
            assert_published(trace, frames, model, preview, speech)
            assert len(frames[0]["memory_refs"]) == 1
        else:
            assert model.early == [None] and not model.sent and not trace.get("oral_finalized")
            assert all(f.get("speech_before") != speech for f in frames)


@pytest.mark.parametrize("approval", [True, False])
def test_reconcile_room_label_only_reuses_independently_verified_lookup(approval):
    with app() as (client, model):
        ask(client, model, "我最喜欢的花是鸢尾。", facts=[("我", "最喜欢的花", "鸢尾", "add", "")])
        split(client, model, wait_for_commit=False, approve=approval, spans=["鸢尾"])
        model.source_vote = dict(owner="player", owner_words="我", presentation="voice",
                                 questions=[["memory", "u0"]])
        speech = "你最喜欢鸢尾。"
        update = plain(speech)
        update["delivery"]["refs"] = ["e0"]
        trace, _, _ = ask(client, model, "我最喜欢哪种花？", event="recall", spoken=speech, update=update,
                          grounded="memory", who="question", recall=True, refs=["e0"])
        assert not trace.get("story_event") and not model.sent
        assert trace.get("consistency") == ("verified_lookup" if approval else "rebind")


def test_interrupted_playback_retains_only_confirmed_input_once(tmp_path, monkeypatch):
    from yining_agent.episode_flow import InputLane

    store = str(tmp_path / "save.db")
    interrupted = []
    understand = InputLane.understand

    async def stop_after_verification(lane, *args, **kwargs):
        await understand(lane, *args, **kwargs)
        assert reactions.published()
        req = lane.req
        args = req.profile_id, req.session_id, req.turn_id
        interrupted.append(core.cancel(*args)["cancelled"])
        interrupted.append(core.cancel(*args)["cancelled"])
        await asyncio.sleep(0)
        pytest.fail("interrupted input task did not stop")

    monkeypatch.setattr(InputLane, "understand", stop_after_verification)
    with app(store) as (client, model):
        core = client.app.state.core
        split(client, model, wait_for_commit=True)
        speech = "這名字念起來好可愛。"
        # Interrupting a streaming HTTP response may propagate an HTTP 409
        # through the transport. Verify persisted state, not that exception.
        with pytest.raises(RuntimeError, match="response already started") as error:
            ask(client, model, "我家小狗的名字是芝麻。", spoken=speech,
                facts=[("我", "寵物名", "芝麻", "add", "")], update=plain(speech))
        assert interrupted == [True, False], str(error.value)
        assert not core.dialogue._inputs
        command(client, 1, "end")
    with app(store, day=2) as (client, _):
        assert sum("芝麻" in item["value"] for item in memories(client)) == 1
