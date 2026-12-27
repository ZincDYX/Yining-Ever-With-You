from types import SimpleNamespace

import pytest

from yining_agent import adjudication, perspective, source_scope
from yining_agent.memory.ledger import Assertion


@pytest.mark.parametrize("question,quote,expected", [
    ("biography", "在外地读了五年书", "在外地读了五年书"),
    ("other", "在外地读了五年书", ""),
    ("prop", "在外地读了五年书", ""),
    ("biography", "在外地工作", ""),
])
def test_only_literal_biography_premises_are_kept(question, quote, expected):
    scope = source_scope.SourceScope(owner="unclear", presentation="unspecified",
                                     premise=quote, question=question)
    assert scope.grounded("你在外地读了五年书，后来呢？").premise == expected


@pytest.mark.parametrize("kind,reject", [
    ("history", True), ("invented", True), ("none", False), ("current", False),
])
def test_own_fact_needs_a_source_even_inside_a_present_reaction(kind, reject):
    view = {"以寧草稿": {"speech": "我每天都自己烤麵包。", "refs": []}}
    data = dict(roles="aligned", grounded="present", speech="ok", answers=[], life=[])
    vote = adjudication.SpeechAudit.model_validate(dict(data, personal=kind), context=view)
    assert (vote.speech == "unsupported") == reject
    with pytest.raises(ValueError):
        adjudication.SpeechAudit.model_validate(data, context=view)


def test_reaction_uses_verified_owners_and_values_without_old_persona_or_scene_facts():
    base = dict(scene=dict(source="asr", objects=[dict(id="old")]), character=dict(
        voice="輕聲", routine="每天寫歌"), evidence={"e1": {"value": "舊版"}}, player="我妹妹改穿白色。",
        recent=[{"player": "老款"}], earlier=[], state={}, avoid_phrasing=[])
    decision = SimpleNamespace(accepted=[Assertion("我妹妹", "衣服", "白色", "update")],
                               action=None, event=None)
    read = SimpleNamespace(recall=False, action="none", who="other", select=[], event="none")
    context = perspective.response_context(base, read, decision)
    actor = perspective.actor(context)
    critic = perspective.speech_review(context, dict(speech="白色很好看。", refs=[]))
    assert actor["current_facts"] == critic["current_facts"]
    assert actor["current_facts"][0]["value"] == "白色"
    assert actor["current_facts"][0]["subject"] == "玩家的妹妹"
    assert not actor["evidence"] and not critic["dialogue"] and not critic["scene"]["objects"]
    assert "每天寫歌" not in str(actor) and "每天寫歌" not in str(critic)
    read.recall = True
    assert perspective.response_context(base, read, decision) is base
    assert base["scene"]["objects"] and base["evidence"]


def test_verified_event_reaction_cannot_import_character_premises_from_previous_questions():
    base = dict(scene=dict(source="text", objects=[dict(id="old")]), character=dict(
        voice="轻声", routine="早上跑步"), player="对不起，我忘了我们的约定。",
        evidence={"e0": dict(value="别人的资料")}, recent=[{"player": "你演过电影吗？"}],
        earlier=[], state={"trust": .55}, avoid_phrasing=[])
    decision = SimpleNamespace(accepted=[], action=None, event="apology")
    read = SimpleNamespace(recall=False, action="none", who="self", select=[], event="apology")
    context = perspective.response_context(base, read, decision)
    assert context["objective"] == dict(event="apology")
    assert context["state"] == base["state"] and context["player"] == base["player"]
    assert not context["recent"] and not context["evidence"] and not context["scene"]["objects"]
    assert context["character"] == dict(voice="轻声")
    base["questions"] = [("memory", "那天发生了什么")]
    assert perspective.response_context(base, read, decision) is base
