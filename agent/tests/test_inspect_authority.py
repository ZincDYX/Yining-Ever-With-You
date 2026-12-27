"""A hallucinated aside never supplies an actuator target or a memory."""
import json
from types import SimpleNamespace as NS

import pytest

from yining_agent.resolution import independent_inspection
from yining_agent import adjudication, episodes

from test_episodes import app, ask, memories


@pytest.mark.parametrize("which,change", [
    ("source", dict(presentation="voice")),
    ("source", dict(presentation="unspecified")),
    ("source", dict(question="prop")),
    ("source", dict(questions=[("memory", "上次呢"), ("other", "里面呢")])),
    ("read", dict(target="another")),
    ("read", dict(recall=True)),
    ("read", dict(who="other")),
    ("read", dict(action="point_at")),
    ("review", dict(roles="swapped")),
    ("review", dict(execution="inspect@another")),
    ("decision", dict(event="promise")),
    ("line", dict(refs=["e4"])),
])
def test_view_permission_is_independent_and_bounded(which, change):
    req = NS(input=NS(source="text", text="一起看看封面吧。"))
    spec = dict(
        read=NS(who="self", confidence=.97, recall=False, event="none", facts=[], select=[],
                link="", action="inspect", target="album"),
        source=NS(question="other", presentation="show", questions=[]),
        line=NS(refs=[], task=""),
        review=NS(request="none", answers=[], speech="unsupported", roles="aligned", execution=""),
        decision=NS(action=NS(type="inspect", target_id="album"), accepted=[], links=[], event=None))
    assert independent_inspection(req, **spec)
    vars(spec[which]).update(change)
    assert not independent_inspection(req, **spec)


@pytest.mark.parametrize("change,expected", [
    ({}, True), ({"target": "book_02"}, False), ({"quote": "第一本書"}, False),
    ({"immediate": False}, False), ({"sole_request": False}, False), ({"unconditional": False}, False),
])
def test_low_confidence_named_request_needs_whole_utterance_and_exact_object(change, expected):
    text = "请和我一起看第一本书。"
    with app() as (client, model):
        model.source_vote = dict(owner="unclear", presentation="show")
        original = model._complete

        async def independent(job):
            policy, raw = [message["content"] for message in job["messages"]]
            if policy.startswith(episodes.BOUNDARY + adjudication.INSPECTION):
                assert set(json.loads(raw)) == {"player", "available"}
                vote = dict(target="book_01", quote=text, immediate=True, sole_request=True, unconditional=True)
                return json.dumps({**vote, **change})
            return await original(job)

        model._complete = independent
        tr, frames, _ = ask(client, model, text, action="inspect", target="book_01", who="question",
                            spoken="一起看吧。", update={"confidence": .78})
        # Mentioning an object is an observation even when the gesture is
        # rejected. A shared experience needs an actual Unity receipt.
        episodes_before_receipt = [r for r in memories(client) if r["kind"] == "episode"]
        assert [(r["key"], r["source_kind"]) for r in episodes_before_receipt] == [
            ("asked_about", "room_topic")
        ]
        assert bool(tr.get("receipt_only")) is expected
        assert bool(frames[-1]["actions"]) is expected
        if expected:
            assert frames[-1]["actions"][0]["target_id"] == "book_01"
