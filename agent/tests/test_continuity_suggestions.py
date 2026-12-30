"""A chooser is not the holder of the preference. Every new join needs a vote."""
import pytest

from test_continuity_recall import item, prepare, review
from yining_agent import grounded_review as guard
from yining_agent.grounded_speech import property_readback


@pytest.fixture(autouse=True)
def continuity(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")


QUESTION = "我和姐姐各挑一件，你会给我们怎么选？"
FABRIC = {"e0": item("棉麻", attribute="偏好材质"),
          "e1": item("丝绒", subject="我姐姐", attribute="偏好材质")}


@pytest.mark.parametrize("answer", [
    "姐姐那份我會挑絲絨，你這份我想選棉麻。",
    "她那份我會挑絲絨，你這份我想選棉麻。",
    "你姐姐的，我推薦絲絨。你的，我會選棉麻。",
    "我選絲絨給妳姐姐，我挑棉麻給妳。",
    "我給妳姐姐挑絲絨，妳用棉麻。",
])
def test_recommendation_requires_independent_recipient_order(monkeypatch, answer):
    args = prepare(QUESTION, answer, FABRIC, refs=("e0", "e1"))
    vote = dict(verdict="ok", basis="cited", owners=["玩家的姐姐", "玩家本人"])
    result, (schema, view, _), trace = review(monkeypatch, args, vote)
    assert schema is guard.AttributionReview and trace["subjects_aligned"]
    assert view["mentions"] == ["丝绒", "棉麻"]
    assert result[1][0].speech_before == answer
    for changes in [dict(owners=vote["owners"][::-1]), dict(owners=["玩家的姐姐"]),
                    dict(basis="present"), dict(verdict="unsupported")]:
        rejected, _, _ = review(monkeypatch, args, vote | changes)
        assert rejected[1] is None


@pytest.mark.parametrize("text", [
    "你这份我会选丝绒，姐姐那份我想挑棉麻。",
    "他那份我会挑丝绒，你这份我想选棉麻。",
    "我选丝绒给你，我会挑棉麻给姐姐。",
    "我的姐姐那份我会选丝绒，你这份我选棉麻。",
    "姐姐最爱丝绒，我最爱棉麻。",
    "姐姐那份我用丝绒做完了，你那份我用棉麻做完了。",
    "姐姐的，我选棉麻给你。姐姐还是用丝绒。",
    "你这份我选棉麻，姐姐那份我推荐丝绒。丝绒好。",
    "你这份我会选棉麻，姐姐那份我推荐羊毛。",
])
def test_no_swap_invention_or_speaker_as_beneficiary(text):
    with pytest.raises(ValueError):
        prepare(QUESTION, text, FABRIC, refs=("e1", "e0"))


def test_an_offline_readback_cannot_authorize_a_suggestion():
    args = prepare(QUESTION, "你这份我会选棉麻，姐姐那份我推荐丝绒。", FABRIC, refs=("e0", "e1"))
    with pytest.raises(ValueError):
        property_readback(args[1][0].line, FABRIC)


@pytest.mark.parametrize("original,surface", [("山谷的薄雾", "山谷薄雾"), ("山谷薄雾", "山谷的薄雾")])
def test_one_particle_change_keeps_both_people_and_all_content(monkeypatch, original, surface):
    picture = {"e0": item(original, attribute="喜欢的图案"),
               "e1": item("枝头的麻雀", attribute="喜欢的图案", subject="我姐姐")}
    speech = f"你这份我会选{surface}，姐姐的我挑枝头的麻雀。"
    args = prepare(QUESTION, speech, picture, refs=("e1", "e0"))
    reading = args[1][0]
    assert len(reading.contextual) == 1 and reading.contextual[0].reconstructed == original
    vote = dict(verdict="ok", basis="cited", owners=["玩家本人", "玩家的姐姐"],
                supplied_by_question=True, qualifiers_intact=True)
    result, (schema, view, _), _ = review(monkeypatch, args, vote)
    assert schema is guard.ContextualReview and view["mentions"] == [surface, "枝头的麻雀"]
    assert view["joins"] == [dict(ref="e0", spoken=surface, supplied="", particle_at=2)]
    assert view["evidence"]["e0"]["value"] == original and result[1][0].speech_before == speech
    for change in [dict(supplied_by_question=False), dict(qualifiers_intact=False),
                   dict(owners=vote["owners"][::-1]), dict(owners=["玩家本人"])]:
        denied, _, _ = review(monkeypatch, args, vote | change)
        assert denied[1] is None


@pytest.mark.parametrize("attribute,original,surface", [
    ("喜欢的图案", "山谷的薄雾", "薄雾"),
    ("喜欢的图案", "山谷的薄雾", "山谷浓雾"),
    ("喜欢的图案", "山谷的薄雾", "薄雾山谷"),
    ("喜欢的图案", "山谷的薄雾", "山谷薄雾，山谷薄雾"),
    ("喜欢的图案", "山谷的薄雾", "《山谷薄雾》"),
    ("喜欢的图案", "破旧的士车", "破旧士车"),
    ("喜欢的图案", "旅行目的地图", "旅行目地图"),
    ("喜欢的图案", "山谷的三朵花", "山谷三朵花"),
    ("喜欢的图案", "周末的晚霞", "周末晚霞"),
    ("喜欢的地点", "高山的花园", "高山花园"),
    ("喜欢的书名", "山谷的薄雾", "山谷薄雾"),
])
def test_particle_cannot_hide_detail_name_or_lexical_content(attribute, original, surface):
    with pytest.raises(ValueError, match="missing"):
        prepare("你会给我挑什么？", surface + "。", {"e0": item(original, attribute=attribute)})


def test_particle_cannot_merge_two_owners():
    rows = {"e0": item("山谷的薄雾", attribute="偏好图案"),
            "e1": item("山谷薄雾", attribute="偏好图案", subject="我姐姐")}
    with pytest.raises(ValueError):
        prepare("给我挑什么？", "你适合山谷薄雾。", rows)
    rows["e1"] = item("山谷薄雾的倒影", attribute="偏好图案", subject="我姐姐")
    with pytest.raises(ValueError):
        prepare("给我挑什么？", "你适合山谷薄雾。", rows)
