"""Read-only repair is distinct from authored and factual answers."""
import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from yining_agent import adjudication, episode_flow, perspective
from yining_agent.resolution import EvidenceScope
from yining_agent.turn_proposal import Delivery
from yining_agent.semantic import Decision
from yining_agent.source_scope import SourceScope


def packet():
    return dict(player="好高兴啊。", previous=[], avoid_phrasing=[], player_profile={},
                state=dict(trust=.7), decision=dict(emotion=dict(joy=2), goal="excluded"),
                scene=dict(source="text", senses={}, objects=[dict(id="prop", canon="excluded")]),
                evidence={"e3": {"value": "excluded"}}, recent=[], earlier=["excluded"],
                character=dict(voice="轻快", life={"test": "excluded"}), delivery=[],
                objective=dict(room="excluded"), continuity=dict(intentions=["excluded"]))


def project(**options):
    read = NS(recall=False, action="none", select=[], who="self", event="none", facts=[])
    scope = SourceScope(owner="unclear", presentation="unspecified", **options)
    return perspective.response_context(packet(), read, Decision(), scope)


def test_social_repair_cannot_be_seeded_by_a_room_biography_or_prior_draft():
    context = project(question="other")
    assert context["objective"] == {"present_only": True}
    assert context["decision"] == {"emotion": {"joy": 2}}
    assert context["state"]["trust"] == .7
    assert "excluded" not in json.dumps(perspective.actor(context))


@pytest.mark.parametrize("options", [
    dict(question="biography"), dict(question="prop"),
    dict(question="other", questions=[("memory", "上次的事")]),
    dict(question="other", disclosures=["u0"]),
])
def test_open_obligations_are_not_replaced_with_social_talk(options):
    assert not project(**options)["objective"].get("present_only")


def reaction():
    return Delivery(speech="你现在愿意跟我说了啊。", move="speak", tone="gentle", face="neutral",
                    gesture="none", gaze="player", strength=.5, refs=["e3"])


def present(**changes):
    fields = dict(life=[], personal="current", roles="aligned", grounded="present", speech="ok", answers=[])
    return adjudication.SpeechAudit(**{**fields, **changes})


@pytest.mark.parametrize("approved", [True, False])
def test_stripping_unused_evidence_requires_independent_review(monkeypatch, approved):
    async def inspect(judge, view, questions, trace):
        assert not view["evidence"] and not view["dialogue"]
        assert not view["以寧草稿"]["refs"]
        return present(speech="ok" if approved else "unsupported")

    monkeypatch.setattr(episode_flow, "review_reply", inspect)
    original = reaction()
    result = asyncio.run(episode_flow.verify_unlinked(None, packet(), original, {}))
    assert original.refs == ["e3"]
    assert bool(result) == approved
    if result:
        assert result[0].speech == original.speech and not result[0].refs


def test_never_strip_a_requested_or_disputed_source():
    scope = EvidenceScope({"e3": {}}, frozenset(), frozenset(), False)
    src = SourceScope(owner="unclear", presentation="unspecified", question="other")
    read = NS(recall=False, select=[], action="none")
    assert scope.can_unlink(read, src, reaction(), present())
    for vote in (present(answers=["e3"]), present(roles="swapped"), present(grounded="memory")):
        assert not scope.can_unlink(read, src, reaction(), vote)
    read.recall = True
    assert not scope.can_unlink(read, src, reaction(), present())


def test_autonomous_follow_up_needs_matching_record_and_topic():
    line = reaction().model_copy(update=dict(speech="攀岩课你觉得怎么样？"))
    vote = present(answers=["e3"])
    read = NS(recall=False, select=[], action="none")
    records = {"e3": dict(experience=True, topic="攀岩课", source="我报名了攀岩课")}
    check = adjudication.speech_review_result
    assert check(vote, line, read, records, initiative=True) == ("", "")
    assert check(vote, line, read, records)[0] == "unsupported"
    assert check(present(), line, read, records, initiative=True)[0] == "unsupported"
    records["e3"]["source"] = "我报名了别的课"
    assert check(vote, line, read, records, initiative=True)[0] == "unsupported"
