"""Test one-record joins and independent ownership checks with offline votes."""
import pytest

from test_continuity_recall import item, prepare, review
from yining_agent import grounded_review as guard


@pytest.fixture(autouse=True)
def continuity(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")


def test_location_can_precede_the_question_predicate(monkeypatch):
    rows = {"e0": item("湿地观鸟", attribute="周末活动"), "e1": item("苍鹭", attribute="最喜欢的鸟")}
    args = prepare("周末我去哪裡觀鳥，最喜歡哪一種？", "週末你去濕地，最喜歡蒼鷺。", rows, refs=("e1", "e0"))
    vote = dict(verdict="ok", basis="cited", owners=["玩家本人"],
                supplied_by_question=True, qualifiers_intact=True)
    result, (schema, view, _), trace = review(monkeypatch, args, vote)
    assert schema is guard.ContextualReview
    assert view["joins"] == [dict(ref="e0", spoken="湿地", supplied="观鸟")]
    assert view["evidence"]["e0"]["value"] == "湿地观鸟"
    assert result[1][0].speech_before == "週末你去濕地，最喜歡蒼鷺。" and trace["contextual_verified"]
    for veto in [dict(supplied_by_question=False), dict(qualifiers_intact=False),
                 dict(owners=["玩家的室友"]), dict(basis="present")]:
        rejected, _, _ = review(monkeypatch, args, vote | veto)
        assert rejected[1] is None


@pytest.mark.parametrize("question,speech,value", [
    ("你喜欢散步，那我去哪里？", "花园。", "花园散步"),
    ("我去哪儿散步？", "花园。", "花园散步半小时"),
    ("我去哪儿散步？", "花园。", "花园散步30分钟"),
    ("我去哪儿散步半天？", "花园。", "花园散步半天"),
    ("我去哪儿散步？", "你妈妈去花园。", "花园散步"),
    ("我去哪儿散步？", "花园。花园。", "花园散步"),
    ("我去哪儿散步？", "公园。", "森林公园散步"),
    ("我去哪儿散步？", "花园。", "花园夜间散步"),
])
def test_no_arbitrary_suffix_owner_or_detail_loss(question, speech, value):
    with pytest.raises(ValueError):
        prepare(question, speech, {"e0": item(value)})


def test_a_location_cannot_be_shared_or_borrowed_across_records():
    question = "我去什么地方写生？"
    for rows in [{"e0": item("山顶写生"), "e1": item("山顶露营", subject="我哥哥")},
                 {"e0": item("山顶写生"), "e1": item("山", subject="我哥哥")},
                 {"e0": item("河边写生"), "e1": item("山顶", subject="我哥哥")},
                 {"e0": item("山顶写生", valid_for=["former"])},
                 {"e0": item("山顶写生", status="superseded")}]:
        with pytest.raises(ValueError):
            prepare(question, "山顶。", rows)


def test_player_and_one_named_relative_still_need_full_attribution(monkeypatch):
    rows = {"e0": item("棉麻"), "e1": item("丝绒", subject="我姐姐")}
    args = prepare("我和姐姐各用什么料子？", "她用絲絨，你用棉麻。", rows, refs=("e0", "e1"))
    vote = dict(verdict="ok", basis="cited", owners=["玩家的姐姐", "玩家本人"])
    result, (schema, view, _), trace = review(monkeypatch, args, vote)
    assert schema is guard.AttributionReview and trace["subjects_aligned"]
    assert view["mentions"] == ["丝绒", "棉麻"] and result[0] == "ok"
    for owners in [vote["owners"][::-1], ["?", "玩家本人"], []]:
        rejected, _, _ = review(monkeypatch, args, dict(vote, owners=owners))
        assert rejected == ("wrong_owner", None)


@pytest.mark.parametrize("question,speech", [
    ("我和姐姐用什么？", "他用丝绒，你用棉麻。"),
    ("我和姐姐用什么？", "她们用丝绒，你用棉麻。"),
    ("我和姐姐用什么？", "她用棉麻，你用丝绒。"),
    ("我和姐姐用什么？", "她用丝绒，你用棉麻，她也用丝绒。"),
    ("我和姐姐、妹妹用什么？", "她用丝绒，你用棉麻。"),
    ("我和表姐用什么？", "她用丝绒，你用棉麻。"),
    ("分别用什么？", "她用丝绒，你用棉麻。"),
])
def test_no_ambiguous_or_conflicting_relative(question, speech):
    rows = {"e0": item("棉麻"), "e1": item("丝绒", subject="我姐姐")}
    with pytest.raises(ValueError, match="wrong_owner"):
        prepare(question, speech, rows, refs=("e0", "e1"))
