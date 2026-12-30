"""A source excerpt cannot outlive its own explicit retraction."""
import pytest

from test_grounded_affect import coordinator, reading, turn
from test_continuity_statements import snapshot
from yining_agent import grounded, semantic
from yining_agent.grounded_affect import apply_affect


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")


@pytest.mark.parametrize("confidence", [.90, .95])
@pytest.mark.parametrize("quote", ["u0", "player"])
def test_withdrawn_statement_is_neither_durable_nor_an_assessment(tmp_path, confidence, quote):
    req = turn("我喜欢阿明，这句话是假的。")
    raw = reading(req, "attraction", target="阿明", quote=quote, confidence=confidence).model_dump()
    for key, schema in (("appraisal", grounded.AppraisalFields), ("feeling", grounded.FeelingFields)):
        raw[key] = dict(zip(schema.model_fields, raw[key], strict=True))
    core = coordinator(tmp_path / "retract.db")
    with core.store.transaction() as db:
        resolved = grounded.resolve_quotes(dict(facts=[], affect=raw), req.input.text)
        trace = {}
        decision = grounded.settle(resolved, req, snapshot(core, db, req), True, trace)
        core.evidence(db, req, decision=decision)
        assert trace["event_check"] == "ambiguous_context"
        assert not decision.testimony and not decision.event and not decision.mind
        assert not core.store.list(db, req.profile_id)


@pytest.mark.parametrize("tail", [
    "。剛剛那句不是真的。", "，我收回剛才說的話。", "。撤回上一句。",
    "，这句话我收回。", "，我说错了。", "。其實我沒有喜歡過他。",
    "。我对她并没有好感。", "，但我不喜欢阿明。",
    "。这不是事实。", "。當我沒說。", "。这句话是她说的。",
])
def test_adjacent_retraction_stops_an_isolated_claim(tail):
    req = turn("我喜欢阿明" + tail)
    result = apply_affect(reading(req, "attraction", target="阿明", quote="我喜欢阿明", confidence=.9),
                          semantic.Decision(), req, {}, [], consent=True, trace={})
    assert not result.testimony


@pytest.mark.parametrize("tail", [
    "，但我不喜欢唱歌。", "。我没吃早饭。", "。我没有收回这句话。", "，她不喜欢他。",
    "。那张票是假的。", "。我喜欢喝茶。这句话是假的。",
])
def test_unrelated_negation_is_not_a_retraction(tail):
    req = turn("我喜歡阿明" + tail)
    result = apply_affect(reading(req, "attraction", target="阿明", quote="我喜欢阿明", confidence=.9),
                          semantic.Decision(), req, {}, [], consent=True, trace={})
    assert result.testimony == "我喜歡阿明" and not result.event and not result.mind


def test_distinct_predicates_in_one_full_quote():
    req = turn("我喜欢阿明，但我不喜欢唱歌。")
    result = apply_affect(reading(req, "attraction", target="阿明", confidence=.9),
                          semantic.Decision(), req, {}, [], consent=True, trace={})
    assert result.testimony == req.input.text


@pytest.mark.parametrize("text,accepted", [
    ("我最近对阿明心动不已。", True), ("我最近對阿明心動不已。", True),
    ("我并不喜欢阿明。", False), ("我未曾喜歡阿明。", False), ("我觉得阿明喜欢我。", False),
    ("我没这样说，我喜欢阿明。", False),
])
def test_attraction_requires_positive_direction_and_consent(text, accepted):
    req = turn(text)
    for consent in (True, False):
        result = apply_affect(reading(req, "attraction", target="阿明", confidence=.9),
                              semantic.Decision(), req, {}, [], consent=consent, trace={})
        assert bool(result.testimony) == (consent and accepted)


@pytest.mark.parametrize("text,accepted", [
    ("我擅自取消了你未来一周的预约。", True), ("我擅自取消了你未來一週的預約。", True),
    ("我没有取消你的预约。", False), ("我并未取消你的预约。", False),
    ("我没落下你的行李。", False), ("我未來得及通知你。", False),
    ("我不曾取消你的预约。", False), ("假設我取消了你的預約。", False),
])
def test_corroborated_deed_keeps_its_actual_polarity(text, accepted):
    req = turn(text)
    result = apply_affect(reading(req, "disclosure", target=text[:-1], confidence=.8),
                          semantic.Decision(), req, {}, [], consent=True, trace={}, corroborated_event="disclosure")
    assert bool(result.event) == accepted
