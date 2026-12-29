"""Separate questions, owners and version windows over one real ledger projection."""
from types import SimpleNamespace

import pytest

from yining_agent.memory.context import Directory
from yining_agent.question_evidence import resolve
from yining_agent.review_contracts import SourceWire
from yining_agent.source_scope import SourceScope


def directory():
    rows, evidence = {}, {}
    for key, name, status, day in (("e0", "我", "active", 3), ("e1", "我", "superseded", 2),
                                   ("e2", "我", "superseded", 1), ("e3", "舅舅", "active", 1),
                                   ("e4", "同事小柳", "active", 2), ("e5", "邻居小柳", "active", 3),
                                   ("e6", "我", "corrected", 2)):
        binding = SimpleNamespace(subject=name, entity=name, attribute="配色", slot="color")
        rows[key] = SimpleNamespace(id=key, binding=binding, status=status, kind="note", day=day,
                                    source_kind="semantic", expires_at=None)
        evidence[key] = dict(subject=name, status=status, value=key, day=day)
    for key, day in (("e7", 2), ("e8", 3)):
        rows[key] = SimpleNamespace(id=key, kind="relationship", day=day, status="active",
                                    source_kind="semantic", binding=None, expires_at=None)
        evidence[key] = dict(day=day, event="promise", source="pledge")
    return Directory(list(rows.values()), [], rows, evidence, {}, 3)


def project(player, questions, **fields):
    data = dict(owner="unclear", owner_words="", subjects=[], items=[], presentation="unspecified",
                veto_words="", disclosures=[], question="other", premise="", continuations=[])
    data.update(fields)
    wire = SourceWire(**data, questions=[dict(kind="memory", span=f"u{i}") | q
                                          for i, q in enumerate(questions)])
    source = SourceScope.model_validate(wire.project(), context=dict(player=player)).grounded(player)
    return resolve(directory(), source, player)


def test_mixed_missing_owner_does_not_suppress_other_answers():
    result = project("我选了什么颜色？姑姑选的呢？我舅舅呢？你觉得怎么样？",
                     [dict(owner="我"), dict(owner="姑姑"), dict(owner="我舅舅"), dict(kind="feeling")],
                     owner="mixed", owner_words="我", subjects=["我", "姑姑", "我舅舅"])
    assert result.allowed == {"e0", "e3"}
    assert result.accepts([["e0"], [], ["e3"], []])
    assert not result.accepts([["e3"], [], ["e0"], []])
    assert not result.accepts([["e0"], ["e3"], [], []])
    assert not result.accepts([["e0"], [], ["e3"], ["e3"]])
    assert not result.accepts([["e0"], [], ["e3"]])
    assert not result.accepts([["e0"], [{}], ["e3"], []])
    assert [q.missing for q in result.parts] == [False, True, False, False]
    view = result.restrict(dict(evidence=directory().evidence))
    assert set(view["evidence"]) == result.allowed
    assert view["question_evidence"]["q1"]["missing"]
    partial = result.restrict(dict(evidence={"e0": {}}))
    assert partial["question_evidence"]["q2"]["allowed"] == []
    assert partial["question_evidence"]["q2"]["missing"]


def test_same_subject_new_and_old_versions_do_not_cross():
    result = project("我现在选的什么？之前呢？最早呢？", [
        dict(owner="我", period=p) for p in ("current", "former", "first")])
    assert [p.allowed for p in result.parts] == [{"e0"}, {"e1"}, {"e2"}]
    assert not result.accepts([["e1"], ["e0"], ["e2"]])
    result = project("我整个过程选过哪些？", [dict(owner="我", period="history")])
    assert result.allowed == {"e0", "e1", "e2"}


@pytest.mark.parametrize("who", ["舅舅", "我舅舅"])
def test_missing_introductory_subject_never_erases_a_named_relative(who):
    result = project("当时定的是哪款？我舅舅的呢？", [dict(owner=""), dict(owner=who)])
    assert result.parts[1].allowed == {"e3"}
    assert result.parts[1].owner == "我舅舅"
    assert result.parts[0].missing


def test_possessive_is_not_a_second_owner():
    result = project("我舅舅选的什么？", [dict(owner="我")], owner="mixed", subjects=["我", "舅舅"])
    assert result.parts[0].missing
    result = project("是什么配色？舅舅选什么？", [dict(owner=""), dict(owner="舅舅")],
                     owner="third_party", owner_words="舅舅")
    assert result.parts[0].missing and result.parts[1].allowed == {"e3"}


def test_names_must_be_in_the_right_question_and_distinct():
    result = project("同事小柳用什么？舅舅呢？", [dict(owner="舅舅"), dict(owner="同事小柳")])
    assert not result.allowed
    result = project("小柳挑什么？我的呢？", [dict(owner="小柳"), dict(owner="我")])
    assert result.parts[0].missing and result.parts[1].allowed == {"e0"}
    result = project("同事小柳用什么？舅舅呢？", [dict(owner="同事小柳"), dict(owner="不存在")])
    assert result.allowed == {"e4"}
    result = project("邻居小柳用的什么？", [dict(owner="小柳")])
    assert result.allowed == {"e5"}


def test_two_event_windows_and_a_property_do_not_share_global_constraints():
    result = project("上一次的约定是什么？今天的约定呢？我之前选的是什么？",
                     [dict(domain="relationship", window="previous_visit"),
                      dict(domain="relationship", window="current_visit"),
                      dict(owner="我", period="former")],
                     event_domain="relationship", event_window="previous_visit")
    assert [p.allowed for p in result.parts] == [{"e7"}, {"e8"}, {"e1"}]
    assert not result.accepts([["e8"], ["e7"], ["e1"]])


def test_single_conflict_cannot_override_old_scope():
    result = project("此前我们说好做什么？", [dict(domain="relationship", window="current_visit")],
                     event_domain="relationship", event_window="previous_visit")
    assert result.parts[0].missing


def test_legacy_source_has_no_new_capabilities():
    result = project("我选哪种颜色？", [{}], owner="player", owner_words="我")
    assert result.allowed == {"e0"}
    assert project("你心情如何？", [dict(kind="feeling")]) is None
