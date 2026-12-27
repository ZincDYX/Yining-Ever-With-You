"""Perspective is a property of the source, independently of surface pronouns."""
import json

import pytest

from test_episodes import app, ask, command
from test_turn_proposal import plain
from yining_agent import adjudication, answer_parts, episodes, perspective
from yining_agent.turn_proposal import PASSIVE, joint_view


def packet():
    evidence = {
        "e0": dict(event="promise", source="我会转告阿桐说的「我会回来」。"),
        "e1": dict(subject="我", value="衣架"),
        "e2": dict(subject="我同学阿桐", value="雨鞋"),
        "e3": dict(action="inspect", target="comic", shared=True, actor="yining"),
        "e4": dict(player_action="point", actor="player"),
        "e5": dict(action="inspect", target="comic", shared=True),
    }
    return dict(player="我答应什么了？你现在怎么想？", scene=dict(source="text", senses={}, objects=[]),
                character={}, state={}, continuity={}, recent=[], earlier=[], avoid_phrasing=[],
                evidence=evidence)


def test_projection_preserves_quotes_and_separates_source_from_performer():
    base = packet()
    joint = joint_view(dict(evidence=base["evidence"]), base)
    actor = perspective.actor(base)
    assert joint["frame"] == actor["frame"] == dict(
        input="player", reply="yining", state="yining", trust="yining>player",
        e0="player", e1="player", e2="other", e3="yining", e4="player")
    assert joint["evidence"]["e0"]["玩家原話"] == base["evidence"]["e0"]["source"]
    assert joint["evidence"]["e1"]["subject"] == "我"
    assert actor["evidence"]["e1"]["subject"] == "玩家本人"
    base["scene"]["handoff"] = {"item": "comic"}
    assert perspective.actor(base)["frame"].keys() & base["evidence"].keys() == {"e0"}


@pytest.mark.parametrize("hidden", [True, False])
def test_unverified_recall_does_not_leak_a_person_or_frame(hidden):
    base = packet()
    base["evidence"] = {}
    perspective.limit_recall(base, hide_premise=hidden)
    actor = perspective.actor(base)
    assert not actor["evidence"] and "frame" not in actor
    if hidden:
        assert "玩家剛說" not in actor and "state" not in actor


@pytest.mark.parametrize("voices,valid", [
    ({"e0": "player", "state": "yining"}, True),
    ({"e0": "player", "state": "yining>player"}, True),
    ({"e0": "player", "state": "yining>yining"}, False),
    ({"e0": "player", "state": "player>yining"}, False),
    ({"e0": "player", "state": "unknown"}, False),
    ({"e0": "other", "state": "yining"}, False),
    ({"e0": "yining", "state": "yining"}, False),
    ({"e1": "player", "state": "yining"}, False),
    ({"e0": "player"}, False),
    (None, False),
])
def test_mixed_review_binds_the_roles_of_each_answer_even_if_global_vote_agrees(voices, valid):
    line = dict(speech="你答应传话。我有点期待。", refs=["e0"])
    review = perspective.speech_review(packet(), line)
    questions = [("memory", "我答应什么了"), ("feeling", "你现在怎么想")]
    payload = dict(roles="aligned", answers=["e0"], personal="current", life=[], speech="ok",
                   grounded="memory", answer_spans=["你答应传话", "我有点期待"])
    # Old projections and single replies use the previous interface.
    assert adjudication.SpeechAudit.model_validate(payload, context=review).roles == "aligned"
    view = answer_parts.review_view(questions, review)
    assert view["check_voices"] and "frame" not in view
    audit = adjudication.SpeechAudit.model_validate(dict(payload, voices=voices), context=view)
    assert (audit.roles == "aligned") == valid
    assert "voices" not in audit.model_dump()


@pytest.mark.parametrize("refs,roles,valid", [
    (["e2", "e3"], {"e2": "other", "e3": "yining"}, True),
    (["e2", "e3"], {"e2": "player", "e3": "yining"}, False),
    (["e2", "e3"], {"e2": "other", "e3": "player"}, False),
    (["e5"], {"e5": "player"}, False),
    (["e6"], {"e6": "yining"}, False),
    ([{"id": "e0"}], {"e0": "player"}, False),
])
def test_subjects_and_actors_must_match_all_cited_sources(refs, roles, valid):
    line = dict(speech="还记得。", refs=refs)
    review = perspective.speech_review(packet(), line)
    verdict = adjudication.SpeechAudit(roles="aligned", answers=[], speech="ok", grounded="present",
                                       voices=dict(roles, state="yining"))
    assert verdict.matches_speakers(review) == valid


@pytest.mark.parametrize("valid_first", [False, True])
def test_mixed_turn_reuses_review_and_only_delivers_the_correct_perspective(valid_first):
    with app() as (client, model):
        ask(client, model, "我的工作台是松木做的。", facts=[("我", "工作台材质", "松木", "add", "")])
        command(client, 1, "end")
        command(client, 1, "next")
        model.source_vote = dict(owner="player", owner_words="我的", presentation="voice",
                                 questions=[["memory", "工作台是什么材料"], ["feeling", "你现在开心吗"]])
        good = "你的工作台是松木的。我现在满开心的。"
        wrong = "我的工作台是松木的。你现在满开心的。"
        first = good if valid_first else wrong
        initial = plain(first)
        initial["delivery"]["refs"] = ["e0"]
        original = model._complete
        reviews = []

        async def judge(job):
            policy, content = [m["content"] for m in job["messages"]]
            if not policy.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                return await original(job)
            view = json.loads(content)
            assert view["check_voices"] and "frame" not in view
            words = view["以寧草稿"]["speech"]
            reviews.append(words)
            voices = {"e0": "player", "state": "yining"} if words == good else {"e0": "yining", "state": "player"}
            out = dict(roles="aligned", answers=["e0"], grounded="memory", speech="ok", life=[],
                       personal="current", answer_spans=["松木", "满开心的"], voices=voices)
            if PASSIVE in policy:
                out.update(passive=True, coherent=True)
            return json.dumps(out)

        model._complete = judge
        trace, frames, _ = ask(client, model, "我的工作台是什么材料？你现在开心吗？", who="question",
                               day=2, recall=True, refs=["e0"], grounded="memory", update=initial, spoken=good)
        assert reviews == ([good] if valid_first else [wrong, good])
        assert not trace["error"] and frames[-1]["speech_before"] == good
        assert all(wrong not in str(frame) for frame in frames)
        if not valid_first:
            assert trace["review_attempts"][0]["reason"] == "speaker_roles"
