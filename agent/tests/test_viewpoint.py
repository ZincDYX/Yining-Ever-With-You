"""A gloss must retain the speaker's spelling, syntax and uncertainty."""
import re

import pytest

from yining_agent.viewpoint import orientation, same_wording


@pytest.mark.parametrize("speaker,words,expected", [
    ("player", "我替妳取了包裹。", "我[玩家]替妳[以寧]取了包裹。"),
    ("yining", "你替我取了包裹？", "你[玩家]替我[以寧]取了包裹？"),
    ("player", "上次是你帮了我。", "上次是你[以寧]帮了我[玩家]。"),
    ("yining", "那天是我幫了你。", "那天是我[以寧]幫了你[玩家]。"),
    ("player", "我没问过你就决定了。", "我[玩家]没问过你[以寧]就决定了。"),
    ("player", "我弟弟拿走了你的书。", "我[玩家]弟弟拿走了你[以寧]的书。"),
    ("yining", "妳媽媽還沒回我嗎？", "妳[玩家]媽媽還沒回我[以寧]嗎？"),
    ("player", "我和同事，我们还没决定。", "我[玩家]和同事，我们[含玩家]还没决定。"),
    ("yining", "我們倆都畫畫。", "我們倆[含以寧]都畫畫。"),
    ("yining", "妳們都去嗎？", "妳們[含玩家]都去嗎？"),
])
def test_direction_only(speaker, words, expected):
    marked = orientation(words, speaker=speaker)
    assert marked == expected
    assert re.sub(r"\[含?(?:玩家|以寧)\]", "", marked) == words


@pytest.mark.parametrize("words", [
    "", "暖和多了。", "自我介绍。", "迷你琴。", "我" * 9, "你" + "呀" * 160,
    "她说我跟你去。", "他告訴我妳不同意。", "我哥问我你想去哪？",
    "她問：我能和你去嗎？", "老师让大家读「你是我的朋友」。", '“我”指你。',
    "同事留言让我找你。", "我们扮演彼此。", "你[玩家]认识我吗？",
])
def test_omit_instead_of_guessing_or_truncating(words):
    assert orientation(words, speaker="player") == ""


@pytest.mark.parametrize("source,reply,aligned", [
    ("我问过你才带走的。", "你問過我，才帶走的。", True),
    ("我把你送给我的书还了。", "你把我送給你的書還了。", True),
    ("我把你送给我的书还了。", "你把你送給我的書還了。", False),
    ("我给你寄了明信片。", "我給你寄了明信片。", False),
    ("我没借你的衣服。", "你借我的衣服。", False),
    ("我沒借你的衣服。", "你沒借我的衣服？", False),
    ("我说我没忘。", "你說你沒忘。", False),
    ("我问你，你为什么走？", "你問我，我為什麼走？", False),
    ("我们暂时不去。", "你們暫時不去。", False),
])
def test_pronoun_comparison_is_a_narrow_wording_hint(source, reply, aligned):
    assert same_wording(orientation(source, speaker="player"), orientation(reply, speaker="yining")) is aligned
