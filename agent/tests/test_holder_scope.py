"""A current-turn vote cannot move a third party to the other family."""
import json

import pytest

from yining_agent.speech_scope import decode, immediate_result


def view(player, speech):
    return dict(玩家原話=player, 以寧草稿=dict(speech=speech, refs=[], move="speak"),
                character={}, scene={}, evidence={})


def immediate(player, speech, **extra):
    vote = dict(scope="disclosure", roles="aligned", supported=True, complete=True, independent=True)
    _, audit = immediate_result(json.dumps(dict(vote, **extra)), view(player, speech))
    return audit


@pytest.mark.parametrize("player,incorrect,correct", [
    ("姐姐帮我订了机票，我的弟弟还没买。", "我弟還沒買嗎？", "你弟還沒買嗎？"),
    ("我室友寄了两本诗集。", "我的室友寄的呀？", "妳室友寄的呀？"),
    ("我妈把相片寄到学校了。", "是我媽媽寄的喔。", "是你媽媽寄的喔。"),
    ("你的同学来过了。", "你同學來啦？", "我同學來啦？"),
])
def test_closed_denial_even_when_legacy_reader_misses_a_possessive(player, incorrect, correct):
    denial = immediate(player, incorrect)
    assert (denial.speech, denial.roles, denial.independent) == ("owner", "swapped", False)
    assert immediate(player, correct).independent


def test_reader_anchors_extended_titles_outside_the_known_vocabulary():
    player = "我的陶艺搭档搬到新工作室了。"
    for reply, expected in (("我陶藝搭檔", False), ("你陶藝搭檔", True)):
        audit = immediate(player, reply + "换地方啦？", holders=[
            dict(source="我的陶艺搭档", reply=reply)])
        assert audit.independent is expected
    hallucinated = immediate(player, "听起来不错呀。", holders=[dict(source="我的陶艺搭档", reply="你搭档")])
    assert not hallucinated.independent


@pytest.mark.parametrize("player,speech", [
    ("我朋友新做了个东西。", "聽起來很有趣耶。"),
    ("她说「我妹妹在图书馆」。", "我妹妹也在嗎？"),
    ("我姐姐的作品得奖了。", "你說的是「我姐姐的作品」這一句嗎？"),
    ("我和你都可以选。", "我想跟你一起選。"),
    ("你哥哥和我哥哥刚碰过面。", "我哥哥也去啦？"),
])
def test_quotes_emotion_and_ambiguous_shared_titles_are_not_swaps(player, speech):
    assert immediate(player, speech).independent


def test_legacy_combined_acknowledgement_cannot_bypass_the_boundary():
    result = dict(owner="unclear", questions=[], disclosures=[], grounded="present", personal="current",
                  life=[], speech="ok", answers=[], independent=True, roles="aligned")
    _, vote = decode(json.dumps(result), view("我队友准备好资料了。", "我隊友好快。"))
    assert vote.roles == "swapped" and not vote.independent
