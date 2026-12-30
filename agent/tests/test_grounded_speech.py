"""The player is addressed as 你. A possessive belongs to its complete phrase."""
import pytest
from pydantic import BaseModel

from yining_agent.grounded_speech import property_readback


class Line(BaseModel):
    speech: str
    refs: list[str]
    kind: str = "memory"


def check(text, *pairs, kind="memory"):
    evidence = {f"e{i}": dict(subject=owner, attribute="生日月", value=value)
                for i, (owner, value) in enumerate(pairs)}
    line = Line(speech=text, refs=list(evidence), kind=kind)
    return property_readback(line, evidence).speech


@pytest.mark.parametrize("owner, words", [
    ("我", "我三月過生日。"),
    ("我", "我記得你的妹妹是三月。"),
    ("我", "他是三月。"),
    ("我妹妹", "你是三月。"),
    ("我妹妹", "我的妹妹是三月。"),
    ("我妹妹", "我妹是三月。"),
    ("我妹妹", "你表妹是三月。"),
    ("我妹妹", "堂妹是三月。"),
    ("我妹妹", "三月是我的妹妹的生日。"),
    ("我妹妹", "三月是你的生日。"),
    ("我姐姐", "妳大姊是三月。"),
    ("我二姐", "妳姊姊是三月。"),
    ("我表姐", "我記得你堂姐是三月。"),
    ("我朋友", "我的朋友是三月。"),
    ("我室友", "你同學是三月。"),
])
def test_single_explicit_owner_conflict(owner, words):
    with pytest.raises(ValueError, match="wrong_owner"):
        check(words, (owner, "三月"))


@pytest.mark.parametrize("owner, words", [
    ("我", "三月呀！"),
    ("我", "我記得是三月。"),
    ("我", "你跟我說過是三月。"),
    ("我", "說到你嘛，是三月。"),
    ("我", "妳的生日是三月。"),
    ("我妹妹", "我記得你妹是三月。"),
    ("我妹妹", "她是三月。"),
    ("我妹妹", "三月。"),
    ("我姊姊", "你姐姐是三月。"),
    ("我的表妹", "妳的表妹是三月。"),
    ("我表姐阿寧", "你表姊阿寧是三月。"),
])
def test_natural_address_and_ellipsis(owner, words):
    assert check(words, (owner, "三月")) == words


def test_each_value_has_its_own_subject_even_without_punctuation():
    facts = (("我", "三月"), ("我的妹妹", "八月"))
    correct = "你三月過生日而你妹妹是八月。"
    assert check(correct, *facts) == correct
    for wrong in ("你八月過生日而你妹妹是三月。", "你三月過生日而我妹妹是八月。", "你是三月，八月。"):
        with pytest.raises(ValueError, match="wrong_owner"):
            check(wrong, *facts)


def test_inverted_answers_keep_the_value_with_its_owner():
    facts = (("我", "三月"), ("妹妹", "八月"))
    reply = "三月是你的生日，八月是妹妹的生日。"
    assert check(reply, *facts) == reply
    with pytest.raises(ValueError, match="wrong_owner"):
        check("三月是你妹妹的生日，八月是你的生日。", *facts)


@pytest.mark.parametrize("reply", ["你是三月。妹妹也是三月。", "你和你妹妹都是三月。"])
def test_repeating_a_value_preserves_both_people_and_stops_after_the_answer(reply):
    facts = (("我", "三月"), ("我妹妹", "三月"))
    assert check(reply + "去年一起慶祝了。", *facts) == reply
    with pytest.raises(ValueError, match="wrong_owner"):
        check("你是三月。", *facts)


def test_names_are_not_shared_across_people_with_the_same_role():
    facts = (("我室友小安", "三月"), ("我室友小雨", "八月"))
    text = "你室友小安是三月，室友小雨是八月。"
    assert check(text, *facts) == text
    with pytest.raises(ValueError, match="wrong_owner"):
        check("你室友小雨是三月，室友小安是八月。", *facts, kind="history")


def test_longer_value_does_not_supply_a_separate_shorter_answer():
    facts = (("我", "茶"), ("我妹妹", "紅茶"))
    with pytest.raises(ValueError, match="wrong_owner"):
        check("你妹妹喜歡紅茶。", *facts)
    text = "你喜歡茶，妹妹喜歡紅茶。"
    assert check(text, *facts) == text


def test_a_person_inside_the_value_is_not_its_holder():
    assert check("我記得你喜歡《我的妹妹》。", ("我", "我的妹妹")) == "我記得你喜歡《我的妹妹》。"


def test_mixed_citations_keep_the_reaction_without_relaxing_property_ownership():
    evidence = dict(e0=dict(subject="我妹妹", attribute="生日月", value="三月"),
                    e1=dict(event="disclosure"))
    line = Line(speech="你妹妹是三月。拆信的事我還是有點介意。", refs=["e0", "e1"])
    assert property_readback(line, evidence).speech == line.speech
    with pytest.raises(ValueError, match="wrong_owner"):
        property_readback(line.model_copy(update={"speech": "我妹妹是三月。拆信的事我還是有點介意。"}), evidence)


def test_relationship_and_unknown_citations_stay_with_the_regular_review():
    line = Line(speech="我還是有點介意。", refs=["e0"])
    assert property_readback(line, {"e0": dict(event="disclosure")}) is line
    assert property_readback(line, {}) is line


@pytest.mark.parametrize("kind", ["now", "uncertain", "scene"])
def test_uncited_replies_pass_through_without_rewording(kind):
    line = Line(speech="我三月再來吧。", refs=[], kind=kind)
    assert property_readback(line, {}) is line
