"""Retention of model-confirmed player boundaries. Model and client are fixtures."""
from types import SimpleNamespace

import pytest

from test_episodes import app, ask, command
from test_initiative_continuity import observe
from test_live import body
from yining_agent.contracts import TurnRequest
from yining_agent.working import WorkingSet


def request_space(c, m):
    text = "等我把這一頁寫完，先別找我說話。"
    ask(c, m, text, source="asr", spoken="嗯。", receipt=True)
    m.secondary = dict(invitation="space", invitation_quote="先別找我說話")
    trace, _, _ = observe(c, m)
    assert trace["invitation"] == "space"
    m.secondary = {}
    return text


@pytest.mark.parametrize("source", ["asr", "text"])
def test_omitted_or_reversed_vote_cannot_reopen_without_a_new_utterance(source):
    with app() as (c, m):
        words = request_space(c, m)
        for vote in [{}, dict(invitation="open", invitation_quote=words)]:
            m.secondary = vote
            trace, frames, _ = observe(c, m, move="offer", spoken="想來挑張唱片嗎？")
            assert trace["invitation"] == "space" and trace["space_conflict"]
            assert not frames[-1]["speech_before"] and not frames[-1]["actions"]
        m.secondary = {}
        ask(c, m, "好了，想聽聽你的主意。", source=source, spoken="讓我挑一下。", receipt=True)
        trace, frames, _ = observe(c, m, move="offer", spoken="先聽聽鋼琴那首？")
        assert trace["invitation"] == "unspecified" and frames[-1]["speech_before"]


@pytest.mark.parametrize("change", ["clear", "new_day"])
def test_boundary_is_not_stored_after_reset_or_between_dates(change):
    with app() as (c, m):
        request_space(c, m)
        if change == "clear":
            c.post("/v1/memories/clear", json=dict(profile_id="case", confirm=True)).raise_for_status()
        else:
            command(c, 1, "end")
            command(c, 1, "next")
        trace, frames, _ = observe(c, m, day=2 if change == "new_day" else 1,
                                   move="speak", spoken="想一起散散步嗎？")
        assert trace["invitation"] == "unspecified" and frames[-1]["speech_before"]


def test_head_movement_gaze_and_point_do_not_count_as_player_words_after_window_rollover():
    work = WorkingSet()
    req = TurnRequest(**body())
    plan = SimpleNamespace(speech_before="")
    decision = SimpleNamespace(replaces=False, mind=None)
    work.add(req, plan, decision)
    recent = work.view(req)[0]["recent"]
    req.input.source = "ambient"
    work.conversation_space(req, "space", recent)
    for i in range(55):
        req.turn_id = f"new{i}"
        req.input.source = ("gaze", "point", "ambient")[i % 3]
        req.world.senses.focus = ("tea_black", "book_01")[i % 2]
        work.add(req, plan, decision)
    assert not work.view(req)[0]["recent"]
    assert work.conversation_space(req, "unspecified", []) == "space"
    req.profile_id = "someone_else"
    assert work.conversation_space(req, "unspecified", []) == "unspecified"
    req.profile_id, req.session_id = "case", "another_session"
    assert work.conversation_space(req, "unspecified", []) == "unspecified"
