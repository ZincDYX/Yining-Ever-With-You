"""Negotiate one reversible expression. Dialogue must still be committed."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_episodes import app, ask
from test_turn_proposal import plain
from yining_agent import live, reactions
from yining_agent.review_stream import ReviewStream
from yining_agent.turn_proposal import JointStream


@pytest.mark.parametrize("interrupt", [True, False])
def test_split_stream_can_signal_before_speech_and_is_owned_by_client(monkeypatch, interrupt):
    async def run():
        gate = asyncio.Event()
        closed = asyncio.Event()

        async def pieces():
            yield '{"listen":["surprised",0.7,'
            yield '"away"],'
            await gate.wait()
            yield '"event":"none"}'

        async def deliver(core, req):
            try:
                assert reactions.instruction()
                for bad in ([], [None, 0, "player"], ["happy", True, "away"],
                            ["sad", 0, "door"], ["angry", float("nan"), "away"],
                            ["smile", .7, "player"], ["sad", 0, "player", "command"]):
                    reactions.offer(bad, {})
                await JointStream(ReviewStream(set(), None), None).consume(pieces())
                reactions.offer(["angry", .8, "player"], {})
                return SimpleNamespace(model_dump_json=lambda: '{"turn_id":"t"}'), None
            finally:
                closed.set()

        monkeypatch.setattr(live, "delivery", deliver)
        req = SimpleNamespace(turn_id="t")
        _, stream = await asyncio.wait_for(reactions.delivery(None, req), 1)
        assert not reactions.instruction()
        assert json.loads(await anext(stream)) == {
            "type": "reaction", "turn_id": "t", "gaze": {"kind": "away"},
            "expression": {"preset": "surprised", "weight": .7, "transition_seconds": .32}}
        assert not closed.is_set()
        if interrupt:
            await stream.aclose()
        else:
            gate.set()
            assert [json.loads(line) async for line in stream] == [
                {"type": "final", "plan": {"turn_id": "t"}}]
        assert closed.is_set()

    asyncio.run(run())


@pytest.mark.parametrize("enabled", [True, False])
def test_compatibility_and_replay(enabled):
    with app() as (client, model):
        if enabled:
            client.headers["X-Yining-Reaction"] = "1"
        tr, frames, req = ask(client, model, "這裡有點安靜。", update=plain(
            "這樣我倒是很喜歡。", listen=["relaxed", .6, "player"]))
        assert not tr["error"]
        if enabled:
            assert frames[0]["type"] == "reaction" and frames[0]["turn_id"] == req["turn_id"]
            assert frames[1]["type"] == "final"
        else:
            assert len(frames) == 1 and frames[0]["speech_before"]
        replay = client.post("/v1/turns", json=req, headers={"Accept": "application/x-ndjson"})
        assert replay.json()["turn_id"] == req["turn_id"]
