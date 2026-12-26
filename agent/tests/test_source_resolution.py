"""Regressions for independent role, source and gesture votes."""
import json
from types import SimpleNamespace

import pytest

from test_episodes import app, ask
from yining_agent import adjudication, episodes, perspective, resolution


@pytest.mark.parametrize("owner,quote_ok,action,allow", [
    ("player", True, "choose", True),
    ("player", False, "choose", False),
    ("player", True, "recall", False),
    ("yining", True, "choose", False),
    ("other", True, "choose", False),
    ("unclear", True, "choose", False),
])
def test_disputed_subject_needs_direct_independent_selection(owner, quote_ok, action, allow):
    text = "我一向愛喝哪一款？指給我看吧。"
    with app() as (client, model):
        ask(client, model, "我最愛紅茶。", facts=[("我", "飲料", "紅茶", "add", "", "drink")])
        model.secondary = dict(action=False, preference_request="character")
        original = model._complete

        async def judge(job):
            system = job["messages"][0]["content"]
            if system.startswith(episodes.BOUNDARY + adjudication.GESTURE):
                assert json.loads(job["messages"][-1]["content"]) == {"player": text}
                return json.dumps(dict(intent=action, owner=owner, immediate=True,
                                       quote=text if quote_ok else text[9:]))
            data = json.loads(await original(job))
            if system.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                data["request"] = "recommend"
            return json.dumps(data)

        model._complete = judge
        tr, frames, _ = ask(client, model, text, who="question", action="point_at", target="tea_black",
                            grounded="memory", spoken="你最喜歡紅茶。", recall=True, refs=["e0"])
        assert tr["player_choice_verified"] is allow
        assert [a["target_id"] for a in frames[-1]["actions"]] == (["tea_black"] if allow else [])


@pytest.mark.parametrize("changes,ok", [
    ({}, True),
    ({"scene_id": "other"}, False),
    ({"scene_span": "這個是我大學做的"}, False),
    ({"scene_span": "做的"}, False),
    ({"request": "recommend"}, False),
    ({"roles": "swapped"}, False),
    ({"answers": ["e0"]}, False),
    ({"grounded": "unsupported"}, False),
    ({"speech": "missing"}, False),
])
def test_authored_story_needs_exact_accessible_evidence(changes, ok):
    fields = dict(answers=[], speech="ok", roles="aligned", grounded="present",
                  scene_id="decoration", scene_span="這是我中學做的")
    review = adjudication.SpeechAudit.model_validate({**fields, **changes})
    scope = resolution.EvidenceScope({}, frozenset(), frozenset(), False)
    line = SimpleNamespace(task="", refs=[])
    read = SimpleNamespace(who="question", action="none")
    prop = dict(id="decoration", background="桌上的小東西", canon="這是我中學做的紙花。")
    assert resolution.authored_answer({"objects": [prop]}, read, review, line, scope) == ok
    prop.pop("canon")
    assert not resolution.authored_answer({"objects": [prop]}, read, review, line, scope)


def test_disclosure_repair_keeps_last_turn_without_reusing_unrelated_evidence():
    packet = dict(scene=dict(source="asr", objects=[{"canon": "故事"}]),
                  earlier=["舊話題"], evidence=dict(e1={}), state=dict(trust=.3))
    perspective.focus_disclosure(packet, ["過去", "剛才"])
    assert packet["recent"] == ["剛才"] and packet["state"]["trust"] == .3
    assert not packet["earlier"] and not packet["evidence"] and not packet["scene"]["objects"]
