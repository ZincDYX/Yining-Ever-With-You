"""Binding version changes must not depend on the ordering of source clauses."""
import json

import pytest
from pydantic import ValidationError

from test_episodes import app, ask, memories
from yining_agent import adjudication, episodes, version_review
from yining_agent.memory.facts import Claim


CHANGE = Claim("我", "最喜欢的运动", "游泳", "update", "e0")
SOURCE = "我换了兴趣，现在最喜欢的运动是游泳。"
VOTE = dict(status="replace", previous="e0", owner="我", value="游泳")


@pytest.mark.parametrize("stored", ["recall", "forgot", "mistake"])
def test_scene_event_ids_are_distinct_from_the_lookup_flag(stored):
    for label in (stored, "room_" + stored):
        payload = dict(event=label, mind=True, action=False, coverage=True, approved=[])
        assert adjudication.InputAudit.model_validate(payload).event == stored
        read = episodes.Reading.model_validate(dict(who="question", event=label, confidence=.98,
                                                   facts=[], recall=False, appraisal=None, feeling=None,
                                                   reliability=None, target="book_01"))
        assert read.event == stored and not read.recall
    with pytest.raises(ValidationError):
        adjudication.InputAudit.model_validate(dict(payload, event="room_betrayal"))


def test_version_prompt_advertises_only_named_approvals():
    assert '"change":' in version_review.PROMPT
    assert '"approved":' not in version_review.PROMPT
    assert adjudication.INDEXED_CLAIMS not in version_review.PROMPT


def sample():
    packet = dict(player=SOURCE, evidence={"e0": dict(subject="我", status="active", value="滑雪")})
    return dict(action="none", facts=[CHANGE._asdict()]), packet


def review(change, **overrides):
    candidate, packet = sample()
    payload = dict(event="none", mind=True, action=False, coverage=True, change=change)
    return version_review.ChangeAudit.model_validate(dict(payload, **overrides),
                                                     context=dict(candidate=candidate, **packet))


@pytest.mark.parametrize("change", [dict(status="decline"), dict(VOTE, previous="e1"), dict(VOTE, owner="同事"),
                                     dict(VOTE, value="兴趣"), dict(VOTE, value="冲浪")])
def test_reviewer_must_confirm_exact_change(change):
    assert not review(change).approved


def test_ambiguous_or_conflicting_vote_cannot_authorize_change():
    assert not review(VOTE, coverage=False).approved
    assert not review(VOTE, action=True).approved
    assert not review(VOTE, omission="游泳").approved
    with pytest.raises(ValidationError):
        review(VOTE, approved=[1], citations={"0": "u1"})
    claim = review(VOTE).bind_claims([CHANGE], SOURCE)
    assert claim.approved == [0] and claim.spans == {"0": SOURCE}


def test_exclude_ambiguous_or_stale_revisions():
    candidate, packet = sample()
    assert version_review.eligible(candidate, packet)
    for text in ("我换了兴趣，邻居最喜欢的运动是游泳。", "我喜欢游泳，后来我改成了游泳。",
                 "我说过，‘他最喜欢的运动是游泳。’"):
        assert not version_review.eligible(candidate, dict(packet, player=text))
    for patch in (dict(status="superseded"), dict(subject="表叔"), dict(temporary=True)):
        row = dict(packet["evidence"]["e0"], **patch)
        assert not version_review.eligible(candidate, dict(packet, evidence={"e0": row}))
    for op in ("add", "temporary", "correct"):
        assert not version_review.eligible(dict(candidate, facts=[CHANGE._replace(operation=op)._asdict()]), packet)


@pytest.mark.parametrize("allowed", [True, False])
def test_only_approved_replacement_changes_timeline(allowed):
    with app() as (client, model):
        ask(client, model, "我最喜欢的运动是滑雪。", facts=[CHANGE._replace(
            operation="add", value="滑雪", previous="")])
        client.headers["X-Yining-Reaction"] = "1"
        original = model._complete
        calls = []

        async def complete(job):
            if version_review.INSTRUCTION in job["messages"][0]["content"]:
                calls.append(job)
                return json.dumps(dict(event="none", mind=True, action=False, coverage=True,
                                       change=VOTE if allowed else dict(status="decline")))
            return await original(job)

        model._complete = complete
        trace, _, _ = ask(client, model, SOURCE, facts=[CHANGE])
        assert len(calls) == 1
        assert trace.get("version_review") is allowed
        assert not trace.get("coverage_retry")
        assert any(row["value"] == "游泳" for row in memories(client)) is allowed
