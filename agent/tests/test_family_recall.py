"""Read-only owner equivalence must preserve independent approval and version boundaries."""
from types import SimpleNamespace as NS

import pytest

from test_recall_subjects import resolve
from yining_agent.adjudication import SpeechAudit
from yining_agent.memory.context import Directory
from yining_agent.memory.facts import owner_key
from yining_agent.resolution import EvidenceScope
from yining_agent.source_scope import SourceScope


@pytest.mark.parametrize("saved,asked", [
    ("我妹妹", "我妹"), ("弟弟", "我的弟"), ("姐姐", "我姐"), ("我妈", "我的媽媽"),
    ("我的爸爸", "我爸"), ("我哥", "我哥哥"),
])
def test_read_only_family_titles(saved, asked):
    scope = resolve(f"我和{asked}各選了什麼？", names=("我", saved, "同桌"),
                    source=dict(owner="mixed", subjects=["我", asked]))
    assert scope.required == {"e0", "e1"} and scope.blocked == {"e2"}
    assert owner_key(saved) != owner_key(asked)


@pytest.mark.parametrize("other", ["我姐", "我姐姐阿怡", "二姐", "大姐小南"])
def test_a_shared_role_is_not_a_unique_identity(other):
    scope = resolve("我和我姐两个人分别选了什么？", names=("我", "姐姐", other),
                    source=dict(owner="mixed", subjects=["我", "我姐"]))
    assert scope.clarify and not scope.repair(["e1"])


@pytest.mark.parametrize("question,subjects", [
    ("我表妹和我分别喜欢什么？", ["我", "妹"]),
    ("我妹选了哪种口味？", ["我", "我妹"]),
    ("我和我同学喜欢什么？", ["我", "同"]),
    ("我妹和我妹妹选了什么？", ["我妹", "我妹妹"]),
    ("我和我妹妹分别喜欢什么？", ["我", "我妹", "我妹妹"]),
])
def test_a_role_substring_or_an_overlapping_span_grants_nothing(question, subjects):
    scope = resolve(question, names=("我", "妹妹"), source=dict(owner="mixed", subjects=subjects))
    assert scope.clarify and not scope.required


def test_one_owner_does_not_gain_access_to_another_relative():
    source = dict(owner="other", owner_words="我妹", subjects=[])
    scope = resolve("我妹喜欢哪种口味？", names=("我", "妹妹", "表妹"), source=source,
                    reader=dict(select=["e2"]), audit=dict(answers=["e2"]))
    assert scope.clarify and set(scope.allowed) == {"e1"}


def test_two_periods_and_two_owners_still_need_matching_review_and_real_source():
    text = "我之前和现在练的乐器各是什么？我姐呢？"
    wire = dict(owner="mixed", owner_words="我", subjects=["我", "我姐"],
                presentation="unspecified", questions=[("memory", "u0"), ("memory", "u1")])
    source = SourceScope.model_validate(wire, context={"player": text}).grounded(text)
    rows = [NS(id=f"e{i}", kind="note", source_kind="attributed_user_statement",
               binding=NS(subject=name, attribute="乐器", entity=name), status=status, expires_at=None)
            for i, (name, status) in enumerate([("我", "active"), ("我", "superseded"), ("姐姐", "active")])]
    book = Directory(rows, [], {row.id: row for row in rows}, {row.id: {} for row in rows}, {}, 3)
    read = NS(recall=True, action="none", period="history", day=0, select=list(book.handles))
    review = SpeechAudit(roles="aligned", grounded="memory", speech="ok", answers=read.select)
    assert EvidenceScope.resolve(book, text, read, review, source).required == set(book.handles)
    review.answers = ["e0", "e1"]
    assert EvidenceScope.resolve(book, text, read, review, source).clarify
    read.period = "current"
    assert "e1" not in EvidenceScope.resolve(book, text, read, review, source).allowed


@pytest.mark.parametrize("full,short,stored", [
    ("我姐夫", "我姐", "我姐姐"),
    ("我的哥们", "我的哥", "哥哥"),
    ("我妹妹小艾", "我妹", "妹妹"),
    ("我弟媳", "我弟", "弟弟"),
])
def test_role_prefix_never_authorizes_a_different_person(full, short, stored):
    names = ("我", stored)
    phrase = f"我和{full}各选了什么？"
    scope = resolve(phrase, names=names, source=dict(owner="mixed", subjects=["我", short]))
    assert scope.clarify and not scope.required
    for words in (short, full):
        source = dict(owner="other", owner_words=words, subjects=[])
        scope = resolve(f"{full}最喜欢什么？", names=names, source=source,
                        reader=dict(select=["e1"]), audit=dict(answers=["e1"]))
        assert scope.clarify and not scope.required


@pytest.mark.parametrize("text,words", [
    ("我姐呢？", "我姐"), ("我的妈最喜欢什么？", "我的妈"), ("我弟的乐器是什么？", "我弟"),
    ("我哥以前爱听什么？", "我哥"), ("你还记得我妹选了哪一个吗？", "我妹")
])
def test_complete_short_role_keeps_its_owner(text, words):
    source = dict(owner="other", owner_words=words, subjects=[])
    scope = resolve(text, names=("我", words[-1] * 2), source=source,
                    reader=dict(select=["e1"]), audit=dict(answers=["e1"]))
    assert scope.required == {"e1"} and not scope.clarify
