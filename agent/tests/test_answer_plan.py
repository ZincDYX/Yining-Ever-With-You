import asyncio
from types import SimpleNamespace

import pytest

from yining_agent import answer_plan as ap
from yining_agent.question_evidence import Part, QuestionEvidence
from yining_agent.structured_output import response_format
from yining_agent.turn_proposal import Delivery


def case():
    plan = QuestionEvidence((
        Part("memory", "我想换什么乐器", "我", "current", frozenset({"e0"})),
        Part("memory", "我弟弟以前呢", "我弟弟", "former", frozenset({"e1"})),
        Part("feeling", "你今天心情如何", "", "current", frozenset())))
    data = {"玩家原話": "我想换什么乐器？我弟弟以前呢？你今天心情如何？",
            "character": {}, "state": {}, "player_profile": {},
            "evidence": {"e0": dict(subject="玩家本人", value="小号"),
                         "e1": dict(subject="玩家的弟弟", value="竹笛"),
                         "e2": dict(subject="玩家的弟弟", value="短笛")}}
    items = [ap.Item(q=f"q{i}", text=text, refs=refs, role=role, status=status, standalone=True)
             for i, (text, refs, role, status) in enumerate([
                 ("你想换小号", ["e0"], "player", "memory"),
                 ("你弟弟以前是竹笛", ["e1"], "other", "memory"),
                 ("我今天挺高兴的", [], "yining", "feeling")])]
    return plan, data, ap.Vote(readonly=True, items=items, whole=True)


def draft(vote):
    return Delivery(speech="。".join(item.text for item in vote.items), refs=["e0", "e1"],
                    tone="gentle", gaze="player", gesture="none", strength=.4, face="neutral", move="speak")


def test_full_answer_preserves_role_value_and_period_per_clause():
    plan, data, vote = case()
    line = draft(vote)
    vote.items.reverse()
    result = ap.evaluate(plan, data, vote, line.model_dump())
    assert result.independent and result.speech == "ok" and result.answers == ["e0", "e1"]
    assert result.complete_candidate(line, data["玩家原話"], [])
    assert "竹笛" not in result.model_dump_json()
    vote.readonly = False
    assert ap.evaluate(plan, data, vote, line.model_dump()) is None


@pytest.mark.parametrize("index,change", [(1, dict(text="我弟弟以前是竹笛")),
    (1, dict(refs=["e2"], text="你弟弟以前是短笛")), (0, dict(text="你想换竹笛")),
    (0, dict(refs=["e1"])), (1, dict(status="unknown")), (2, dict(role="player")),
    (2, dict(refs=["e0"])), (1, dict(role="player")), (0, dict(status="reject"))])
def test_only_offending_question_is_rejected(index, change):
    plan, data, vote = case()
    vote.items[index] = vote.items[index].model_copy(update=change)
    line = draft(vote)
    result = ap.evaluate(plan, data, vote, line.model_dump())
    assert not result.independent and not result.answers
    assert [v is None for v in result._checked.items] == [i == index for i in range(3)]


@pytest.mark.parametrize("outage", [False, True])
def test_isolated_repair_never_sends_siblings_or_rejected_claim(monkeypatch, outage):
    plan, data, vote = case()
    vote.items[1] = vote.items[1].model_copy(update=dict(text="我弟弟是短笛", status="reject"))
    line = draft(vote)
    result = ap.evaluate(plan, data, vote, line.model_dump())
    trace, calls = {}, []

    async def ask(model, prompt, view, schema, stage):
        assert set(view["evidence"]) == {"e1"}
        assert set(view["question_evidence"]) == {"q0"}
        assert "短笛" not in str(view) and "小号" not in str(view)
        calls.append(stage)
        if outage:
            raise asyncio.TimeoutError
        row = dict(q="q0", text="你弟弟原来是竹笛", refs=["e1"])
        if schema is ap.Fix:
            return ap.Fix(items=[ap.Phrase(**row)])
        assert "refs" not in view["以寧草稿"]
        item = ap.Item(**row, role="other", status="memory", standalone=True)
        return ap.Vote(readonly=True, items=[item], whole=True)

    monkeypatch.setattr(ap, "_ask", ask)
    repaired = asyncio.run(ap.assemble(None, None, data, result, line, [], trace, 4.))
    assert calls == (["part_repair"] if outage else ["part_repair", "speech_review"])
    assert trace["partial_answer"] is outage
    assert "你想换小号" in repaired.speech and "我今天挺高兴" in repaired.speech
    assert "短笛" not in repaired.speech and ("竹笛" in repaired.speech) != outage
    assert repaired.refs == (["e0"] if outage else ["e0", "e1"])


def test_unsupported_phrase_cannot_be_used_as_an_isolated_answer():
    plan, data, vote = case()
    line = draft(vote)
    vote.items[0].text = "你喜欢小号"
    vote.items[1].q = "q2"
    result = ap.evaluate(plan, data, vote, line.model_dump())
    assert not result.independent and not any(result._checked.items)


def test_strict_wire_has_no_open_keys():
    for schema in (ap.Vote, ap.Fix):
        spec = response_format(SimpleNamespace(live_format="json_schema"), schema)
        assert spec["json_schema"]["strict"]
