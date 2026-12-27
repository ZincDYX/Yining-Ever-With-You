"""A later description of the same event cannot establish a new occurrence."""
import asyncio
from typing import NamedTuple

import pytest

from yining_agent import adjudication, episode_flow, semantic
from yining_agent.source_scope import SourceScope


class Reading(NamedTuple):
    event: str = "breach"
    who: str = "self"
    link: str = ""
    recall: bool = False
    confidence: float = .95

    def model_copy(self, update):
        return self._replace(**update)


@pytest.mark.parametrize("text", [
    "朋友來電話聊了自己的煩惱。", "剛接到電話，外面下雪了。", "她没接电话，我有点担心。",
    "我用手机看漫画。", "他說通話時自己走神了。"
])
def test_communication_alone_is_not_a_contact_identifier(text):
    assert not semantic.PRIVATE.search(text)


@pytest.mark.parametrize("text", [
    "能不能留下你的电话号码", "請給我手機號", "電話是零九一二", "電話：二零", "请记一下 １ ２ ３ ４ ５",
    "联系方式发给我", "请记一下幺三八-四二", "电话多少", "忘记这个号码 004-35-00",
])
def test_contact_requests_and_dictated_numbers_remain_isolated(text):
    assert semantic.PRIVATE.search(text)


def test_question_indices_are_expanded_into_the_original_utterance():
    src = SourceScope.model_validate_json(
        '{"owner":"unclear","presentation":"unspecified","questions":[["memory","u0"],["feeling","u1"]]}',
        context=dict(player="之前怎么了？你现在想聊吗？"))
    assert src.questions == [("memory", "之前怎么了"), ("feeling", "你现在想聊吗")]


@pytest.mark.parametrize("proof,ok", [
    ("", False), ("旧同事", False), ("被告知", False), ("昨天又有了新的对象", True),
])
def test_new_incident_requires_distinct_evidence_from_this_turn(proof, ok):
    player = "除了旧同事那次，昨天又有了新的对象。"
    prior = {"e0": dict(event="betrayal", source="我和旧同事谈过。")}
    vote = adjudication.Observation(event="betrayal", quote=player, new_evidence=proof)
    assert adjudication.new_incident(vote, player, prior) is ok


@pytest.mark.parametrize("outcome", ["nothing", "new", "unavailable", "contradiction"])
def test_repeat_needs_an_independent_full_input_read(monkeypatch, outcome):
    text = "还想和你说说昨天又迟到的事。"
    read = Reading()
    initial = adjudication.InputAudit(event="breach", quote=text, agent="player", recipient="yining",
                                     mind=True, approved=[], action=False, coverage=True)
    reader = dict(player=text, evidence={"e1": dict(event="breach", source="我去年迟到了。")})
    async def verify(judge, prompt, view, *args):
        assert view["prior"] == reader["evidence"] and adjudication.OCCURRENCE in prompt
        if outcome == "unavailable":
            raise asyncio.TimeoutError
        return adjudication.Observation(event="none" if outcome == "contradiction" else "breach",
                                        quote=text, agent="player", recipient="yining",
                                        new_evidence="昨天又迟到" if outcome == "new" else "")
    monkeypatch.setattr(episode_flow, "audit", verify)
    trace = {}
    _, approved, _ = asyncio.run(episode_flow.reconcile(None, reader, read, initial, trace))
    assert trace["distinct_incident"] is (outcome == "new")
    assert approved.confirms(read, text) is (outcome == "new")


@pytest.mark.parametrize("earlier,now,unique,proposed,accepted", [
    ("没去车站", "放你鸽子", True, "", True),
    ("没去车站", "放你鸽子", True, "e2", True),
    ("没去车站", "放你鸽子", True, "e3", False),
    ("没去书店", "放你鸽子", True, "", False),
    ("没去车站", "替你买票", True, "", False),
    ("没去车站", "放你鸽子", False, "", False),
])
def test_recover_parent_cannot_choose_by_recency_or_rewrite_a_conflicting_reference(
        monkeypatch, earlier, now, unique, proposed, accepted):
    text = "对不起，那天在车站放你鸽子。"
    source = dict(e2=dict(event="breach", status="unresolved", source="我昨天没去车站接你。"),
                  e3=dict(event="breach", status="unresolved", source="今天聚餐又迟到了。"),
                  e4=dict(event="breach", status="acknowledged", source="我没去书店。"))
    read = Reading(event="apology", link=proposed)
    audit = adjudication.InputAudit(event="apology", quote=text, agent="player", recipient="yining",
                                    mind=True, coverage=True, approved=[], action=False)

    async def verify(judge, prompt, view, schema, *args):
        assert set(view["pending"]) == {"e2", "e3"}
        if schema is adjudication.Observation:
            return schema(event="apology", quote=text, parent="e2", agent="player", recipient="yining")
        return schema(unique=unique, parent="e2", current=now, original=earlier)

    monkeypatch.setattr(episode_flow, "audit", verify)
    trace = {}
    result, revised = asyncio.run(episode_flow.recover_parent(None, text, source, read, audit, trace))
    assert (trace["parent_recovery"] == "verified") is accepted
    assert revised.parent == ("e2" if accepted else "")
    assert result.link == ("e2" if accepted else proposed)
