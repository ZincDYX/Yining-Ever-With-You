"""Per-owner source evidence for a shared question, including a collapsed owner vote."""
from types import SimpleNamespace as NS

import pytest

from test_episodes import app, ask, command
from yining_agent.adjudication import SpeechAudit
from yining_agent.memory.context import Directory
from yining_agent.resolution import EvidenceScope
from yining_agent.source_scope import SourceScope


def test_one_shared_question_keeps_both_reviewed_answers_across_visits(tmp_path):
    path = tmp_path / "shared.db"
    with app(path) as (c, m):
        m.secondary = dict(citations={"0": "u0", "1": "u1"}, subjects={"0": "我", "1": "我同學"}, direct=[0])
        trace, _, _ = ask(c, m, "我選了靛青色，我同學選了桃紅色。", who="other",
                          facts=[("我", "顏色", "靛青色", "add", ""), ("我同學", "顏色", "桃紅色", "add", "")])
        assert trace["fact_results"] == ["ADD", "ADD"]
        command(c, 1, "end")
    with app(path, day=2) as (c, m):
        m.source_vote = dict(owner="player", owner_words="我", subjects=["我", "我同學"],
                             presentation="unspecified", questions=[["memory", "u0"]])
        answer = "你同學選了桃紅色，你選的是靛青色。"
        trace, frames, _ = ask(c, m, "我跟我同学各选了哪种颜色？", day=2, who="question",
                               recall=True, refs=["e0", "e1"], grounded="memory", spoken=answer)
        assert trace["source_owner"] == "player" and not trace["error"] and trace["repairs"] == 0
        assert frames[-1]["speech_before"] == answer and len(frames[-1]["memory_refs"]) == 2
        assert not frames[-1]["actions"]


def resolve(text="我跟我同学各选了哪种颜色？", *, names=("我", "我同學", "隊友"), source=None,
            reader=None, audit=None):
    rows = [NS(id=f"e{i}", kind="note", source_kind="attributed_user_statement",
               binding=NS(subject=name, attribute="顏色", entity=name), status="active", expires_at=None)
            for i, name in enumerate(names)]
    book = Directory(rows, [], {row.id: row for row in rows}, {row.id: {} for row in rows}, {}, 2)
    wire = dict(owner="player", owner_words="我", subjects=["我", "我同學"],
                presentation="unspecified", questions=[["memory", "u0"]])
    vote = SourceScope.model_validate({**wire, **(source or {})}, context={"player": text}).grounded(text)
    read = NS(**{**dict(recall=True, action="none", period="current", day=0,
                       select=["e1", "e0"]), **(reader or {})})
    check = SpeechAudit(**{**dict(roles="aligned", grounded="memory", speech="ok",
                                 answers=["e0", "e1"]), **(audit or {})})
    return EvidenceScope.resolve(book, text, read, check, vote)


@pytest.mark.parametrize("owner,words", [("player", "我"), ("third_party", "同学"), ("mixed", "同学")])
def test_personal_and_named_answers_are_confined_to_corroborated_handles(owner, words):
    scope = resolve("同学选哪种颜色？我的呢？", source=dict(
        owner=owner, owner_words=words, subjects=["同学", "我"], questions=[["memory", "u0"], ["memory", "u1"]]))
    assert scope.required == scope.allowed.keys() == {"e0", "e1"}
    assert not scope.clarify and scope.blocked == {"e2"}


def test_shared_question_can_cover_three_distinct_people_without_granting_a_fourth():
    ids = ["e2", "e0", "e1"]
    scope = resolve("队友、我同学还有我选了什么颜色？", names=("我", "我同學", "隊友", "鄰居"),
                    source=dict(owner="mixed", owner_words="队友", subjects=["队友", "我同学", "我"]),
                    reader=dict(select=ids), audit=dict(answers=ids))
    assert scope.required == set(ids) and scope.blocked == {"e3"}


@pytest.mark.parametrize("changes", [
    dict(source=dict(subjects=[])),
    dict(source=dict(subjects=["我"])),
    dict(source=dict(subjects=["我", "隊友"])),
    dict(source=dict(subjects=["我同學", "同學"])),
    dict(source=dict(questions=[["feeling", "u0"]])),
    dict(source=dict(presentation="show")),
    dict(reader=dict(action="point_at")),
    dict(reader=dict(select=["e0"])),
    dict(audit=dict(answers=["e1"])),
    dict(audit=dict(roles="swapped")),
    dict(audit=dict(speech="owner")),
    dict(audit=dict(grounded="unknown")),
    dict(audit=dict(request="recommend")),
    dict(audit=dict(execution="point_at@tea_black")),
    dict(reader=dict(select=["e0", "e1", "e2"]), audit=dict(answers=["e0", "e1", "e2"])),
])
def test_absent_or_disputed_subjects_cannot_override_the_owner_filter(changes):
    scope = resolve(**changes)
    assert "e1" in scope.blocked and "e1" not in scope.allowed


def test_named_subjects_cannot_restore_rows_outside_the_requested_period():
    scope = resolve(reader=dict(period="former"))
    assert not scope.allowed and not scope.required


@pytest.mark.parametrize("text,unit", [
    ("我同学选了哪种颜色？", "u0"),
    ("我的同学选了哪种颜色？", "u0"),
    ("我来了。我同学选了哪种颜色？", "u1"),
    ("同学先走了，我选的颜色是什么？", "u1"),
])
def test_a_possessive_or_a_bystander_is_not_a_second_question_subject(text, unit):
    scope = resolve(text, source=dict(subjects=["我", "同学"], questions=[["memory", unit]]))
    assert scope.clarify and not scope.repair(["e1"])


def test_corroboration_cannot_disambiguate_a_short_name():
    scope = resolve("阿沐和我各选了哪种颜色？", names=("我", "阿沐", "同事阿沐"),
                    source=dict(subjects=["我", "阿沐"]))
    assert "e1" in scope.blocked and scope.clarify


def test_shared_unit_retains_two_separate_answer_obligations():
    text = "我和我同学分别选了哪种颜色？"
    wire = dict(owner="mixed", presentation="unspecified", subjects=["我", "我同學"],
                questions=[["memory", "u0"], ["memory", "u0"]])
    source = SourceScope.model_validate(wire, context={"player": text}).grounded(text)
    assert source.questions == [("memory", "我"), ("memory", "我同学")]
    assert resolve(text, source=wire).required == {"e0", "e1"}
    assert resolve(text, source=wire, audit=dict(answers=["e0"])).clarify


@pytest.mark.parametrize("text,names", [
    ("我同事爱听什么？", ["我", "同事"]),
    ("我和队友爱听什么？", ["我", "邻居"]),
    ("我和队友爱听什么？", ["队友", "队友"]),
    ("我出去了。邻居爱听什么？", ["我", "邻居"]),
    ("我和队友爱听什么？", ["我"]),
])
def test_repeated_unit_never_suppresses_an_ambiguous_or_missing_owner(text, names):
    with pytest.raises(ValueError, match="distinct spans"):
        resolve(text, source=dict(owner="mixed", subjects=names, questions=[["memory", "u0"]] * 2))
