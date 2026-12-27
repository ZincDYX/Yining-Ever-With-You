import asyncio
import json

import pytest

from yining_agent import acting, adjudication, event_recovery


@pytest.mark.parametrize("override,accepted", [
    ({}, True),
    (dict(complete=False), False),
    (dict(complete="true"), False),
    (dict(report=dict(source="我沒有晚到。")), False),
    (dict(report=dict(quote="你沒來。")), False),
    (dict(report=dict(asks_report=False)), False),
    (dict(report=dict(actor_is_player=False)), False),
    (dict(report=dict(supported=False)), False),
    (dict(feeling=dict(asks_current_feeling=False)), False),
    (dict(feeling=dict(only_current_feeling=False)), False),
    (dict(feeling=dict(event_ref="e2")), False),
    (dict(feeling=dict(consistent=False)), False),
    (dict(feeling=dict(quote="我不在乎。")), False),
])
def test_compound_answer_requires_two_matching_parts_and_one_event(override, accepted):
    text, report, feeling = "我晚到了兩個鐘頭。", "你說你晚了兩個小時。", "我還有點悶。"
    line = acting.Performance(move="speak", refs=["e2"], speech="舊稿不能外流。",
                              movement="approach", gesture="nod", gaze="comic",
                              tone="soft", face="sad", strength=.5)
    eligible = dict(e1=dict(event="breach", status="unresolved", source=text),
                    e2=dict(event="breakup", status="unresolved", source="我們分開吧。"),
                    e3=dict(event="breach", status="resolved", source="我忘了。"))
    packet = dict(player="上回我遲到多久？你還生氣嗎？", state={"sadness": .4})
    record = dict(asks_report=True, supported=True, actor_is_player=True, event_ref="e1",
                  source=text, quote=report)
    mood = dict(asks_current_feeling=True, only_current_feeling=True, event_ref="e1",
                quote=feeling, consistent=True)
    calls, trace = [], {}

    async def draft(_, system, data, limit):
        calls.append("draft")
        assert set(data["pending"]) == {"e1", "e2"} and line.speech not in str(data)
        return json.dumps(dict(kind="both", speech=report, feeling=feeling, event_ref="e1"))

    async def judge(_, system, data, schema, *args):
        calls.append("review")
        assert data["speech"] == report and data["feeling"] == feeling
        assert line.speech not in str(data) and "e3" not in data["pending"]
        return schema.model_validate(dict(complete=override.get("complete", True),
                                          report=record | override.get("report", {}),
                                          feeling=mood | override.get("feeling", {})))

    result = asyncio.run(event_recovery.reviewed_event(
        None, None, packet, line, eligible, trace, request=draft, audit=judge))
    assert calls == ["draft", "review"]
    assert report not in str(trace) and feeling not in str(trace) and text not in str(trace)
    if accepted:
        assert result.speech == report + feeling and result.refs == ["e1"]
        assert (result.movement, result.gesture, result.gaze) == ("stay", "none", "player")
    else:
        assert result is None


@pytest.mark.parametrize("kind,speech,feeling", [
    ("both", "", "還在意。"), ("both", "你說過了。", " "),
    ("both", "你說過了。", "你說過了。"), ("reported_event", "你忘了。", "別的話。"),
    ("feeling", "我很煩。", "後續台詞。"), ("both", "甲" * 40, "乙" * 41),
])
def test_parts_cannot_smuggle_unchecked_text(kind, speech, feeling):
    assert not adjudication.FeelingDraft(
        kind=kind, speech=speech, feeling=feeling, event_ref="e1").valid_parts()
