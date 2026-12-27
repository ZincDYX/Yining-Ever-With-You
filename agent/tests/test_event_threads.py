"""Reviewed follow-ups must remain answerable without silently changing their cause."""
import asyncio
import json

import pytest

from yining_agent import acting, event_recovery, perspective


def records():
    return {
        "e1": dict(event="breach", status="acknowledged", order=2, source="我把借你的畫冊弄濕了。"),
        "e7": dict(event="apology", status="observed", order=9, source="剛才那件事很抱歉。", parents=["e1"]),
        "e3": dict(event="breach", status="unresolved", order=6, source="我忘記回電話了。"),
    }


@pytest.mark.parametrize("where,change", [
    ("e1", {"source": ""}), ("e1", {"order": 10}), ("e1", {"status": "superseded"}),
    ("e7", {"parents": []}), ("e7", {"parents": ["e7"]}), ("e7", {"parents": ["e3"]}),
    ("e7", {"parents": ["e1", "e3"]}), ("e7", {"source": ""}), ("e7", {"order": 2}),
])
def test_nearby_events_and_incomplete_sources_cannot_substitute_for_a_link(where, change):
    history = records()
    history[where].update(change)
    assert not event_recovery.linked_sources(history, {"e7", "e1"})
    assert not event_recovery.linked_sources(history, {"e1", "e2"})
    assert not event_recovery.linked_sources(history, {"e1", "e3", "e7"})


def test_current_affect_and_the_source_are_available_to_both_actor_and_critic():
    state = {"affect": {"sadness": .65}, "relationship": {"trust": .5}}
    base = dict(state=state, evidence=records(), objective=dict(period="current"),
                scene=dict(source="text", objects=[{"id": "shelf"}], senses={}), character={},
                recent=[], player="之前你為什麼生氣？現在還好嗎？")
    perspective.focus_recall(base, frozenset(["e7", "e1"]))
    actor = perspective.actor(base)
    review = perspective.speech_review(base, dict(speech="候選", refs=["e7", "e1"], move="speak"))
    assert actor["state"] == review["state"] == state
    assert actor["evidence"] == review["evidence"]
    assert set(review["evidence"]) == {"e1", "e7"}
    assert review["evidence"]["e7"]["parents"] == ["e1"]
    assert not review["scene"]["objects"] and "objective" not in review


@pytest.mark.parametrize("fault", [
    "", "no_link", "no_confirmation", "unrelated_source", "wrong_reference", "wrong_mood",
    "incomplete", "invented_words", "feeling_only",
])
def test_linked_history_requires_the_original_words_and_a_separate_affect_check(fault):
    history = records()
    line = acting.Performance(move="speak", refs=[], speech="不應該沿用的舊稿。",
                              movement="bed", gesture="nod", gaze="comic",
                              tone="soft", face="sad", strength=.5)
    words, feeling = "你當時說把畫冊弄濕了。", "我現在還有點心疼。"
    packet = dict(player="我那次是為了什麼道歉？你心情怎麼樣？", state={"sadness": .45})

    async def draft(_, system, data, limit):
        assert set(data["pending"]) == {"e1"} and set(data["followup"]) == {"e7"}
        assert line.speech not in str(data) and "e3" not in str(data)
        if fault == "feeling_only":
            return json.dumps(dict(kind="feeling", speech=feeling, event_ref="e1"))
        return json.dumps(dict(kind="both", speech=words, feeling=feeling, event_ref="e1"))

    async def review(_, system, data, schema, *args):
        assert data["state"] == packet["state"] and data["speech"] == words
        assert data["followup"]["e7"]["parents"] == ["e1"]
        assert "linked" in system and line.speech not in str(data)
        report = dict(asks_report=True, supported=True, actor_is_player=True, event_ref="e1",
                      source=history["e3" if fault == "unrelated_source" else "e1"]["source"],
                      quote=words if fault != "invented_words" else "我只是不小心。")
        if fault != "no_confirmation":
            report["linked"] = fault != "no_link"
        mood = dict(asks_current_feeling=True, only_current_feeling=True, quote=feeling,
                    event_ref="e7" if fault == "wrong_reference" else "e1", consistent=fault != "wrong_mood")
        return schema.model_validate(dict(complete=fault != "incomplete", report=report, feeling=mood))

    trace = {}
    reply = asyncio.run(event_recovery.reviewed_event(
        None, None, packet, line, history, trace, request=draft, audit=review, required={"e1", "e7"}))
    assert trace["linked_review"]
    assert words not in str(trace) and history["e1"]["source"] not in str(trace)
    if not fault:
        assert reply.refs == ["e1", "e7"] and reply.speech == words + feeling
        assert reply.movement == "stay" and reply.gesture == "none"
    else:
        assert reply is None
