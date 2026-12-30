"""Uncited reactions cannot borrow a past event or reverse the two actors."""
import pytest

from test_continuity_recall import prepare, review
from yining_agent import grounded_review as guard


@pytest.fixture(autouse=True)
def continuity(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")


def inspect_reply(monkeypatch, player, reply, **changes):
    memory = {"e0": dict(event="statement", status="observed", source="我替你送回了畫冊。")}
    args = prepare(player, reply, memory, refs=[], kind="now")
    vote = dict(verdict="ok", basis="present", source="u0", direct_statement=True,
                all_claims_supported=True, source_actor="player", reply_actor="player")
    result, (schema, view, _), trace = review(monkeypatch, args, vote | changes)
    assert schema is guard.UncitedReport
    assert not view["evidence"] and view["available"] and view["units"]
    assert trace["current_report_supported"] == (result[0] == "ok")
    return result


STANCE = dict(source="stance", direct_statement=False, source_actor="none", reply_actor="none")


def test_character_source_fits_verified_schema():
    report = guard.UncitedReport(source="character", source_actor="yining", reply_actor="yining",
                                 direct_statement=False, all_claims_supported=True, verdict="ok", basis="present")
    view = {"character": {"life": "從前學過陶藝。"}}
    assert guard._report_issue(report, view, "從前學過陶藝。") is None
    assert guard._report_issue(report, view, "從前和你一起學過陶藝。") == "unsupported"


@pytest.mark.parametrize("source", ["u0", "u1", "e0", "u8", ""])
def test_future_question_cannot_authorize_a_past_exchange(monkeypatch, source):
    result = inspect_reply(monkeypatch, "以後還有臨時狀況，你願意先找我嗎？",
                           "願意啊。上回你落下的畫冊，是我送回去的。", source=source)
    assert result == ("unsupported", None)


@pytest.mark.parametrize("reply", [
    "當然。上次那個包裹，你最先想到的人就是我。",
    "你替我交了報名表，真好。",
    "那天不是你陪我去的嗎？",
])
def test_stance_cannot_launder_embedded_history(monkeypatch, reply):
    assert inspect_reply(monkeypatch, "想跟我去嗎？", reply, **STANCE) == ("unsupported", None)


@pytest.mark.parametrize("changes,reason", [
    (dict(reply_actor="yining"), "wrong_owner"), (dict(source_actor="other"), "wrong_owner"),
    (dict(source="e0"), "unsupported"), (dict(direct_statement=False), "unsupported"),
    (dict(all_claims_supported=False), "unsupported"), (dict(verdict="unsafe"), "unsafe"),
])
def test_player_utterance_and_reply_have_independent_actor_checks(monkeypatch, changes, reason):
    result = inspect_reply(monkeypatch, "我昨天替你還了書。", "昨天我替你還了書。", **changes)
    assert result == (reason, None)


def test_just_told_past_event_is_eligible_without_an_old_memory(monkeypatch):
    result, (plan, refs) = inspect_reply(monkeypatch, "我昨天替你還了書。", "昨天你替我還了書？謝謝。")
    assert result == "ok" and not refs and not plan.memory_refs and not plan.actions


def test_same_pronoun_does_not_mean_same_actor_even_if_the_vote_agrees(monkeypatch):
    result = inspect_reply(monkeypatch, "我替你取了快遞。", "我替你取了快遞。")
    assert result == ("wrong_owner", None)


def test_only_an_explicitly_approved_complete_first_sentence_survives(monkeypatch):
    result, (plan, refs) = inspect_reply(monkeypatch, "你願意去嗎？", "很想去。昨天是你替我報的名。",
                                       verdict="first_only", **STANCE)
    assert result == "ok" and plan.speech_before == "很想去。" and not refs
    rejected = inspect_reply(monkeypatch, "想去嗎？", "上回你去過。很想去。", verdict="first_only", **STANCE)
    assert rejected == ("unsupported", None)


@pytest.mark.parametrize("speech", ["如果那天有空，我也會想去。", "我記不清上次是哪一天了。"])
def test_non_assertions_can_mention_time(monkeypatch, speech):
    result, (plan, _) = inspect_reply(monkeypatch, "你怎麼想？", speech, **STANCE)
    assert result == "ok" and plan.speech_before == speech
