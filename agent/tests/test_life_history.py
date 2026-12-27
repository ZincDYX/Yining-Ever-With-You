"""The critic sees authored facts but cannot promote a generated anecdote to canon."""
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from test_episodes import app, ask
from yining_agent import acting, adjudication, episodes, life_history, perspective
from yining_agent.story import ACTIVE


def view_for(speech):
    card = {
        "identity": {"age": 24}, "interests": ["愛畫插畫和收集明信片"],
        "voice": "喜歡說自己很會烤蛋糕", "limits": [],
        "bio": "我住在海邊。", "routine": "放假時有時去圖書館整理舊雜誌。",
        "author": {"past": "我讀高中時參加過合唱團。", "meeting": "我們在書展認識。",
                   "repair": "我聽錯了，對不起。", "lines": "我昨天烤了蛋糕。"},
    }
    scene = {"day": 2, "source": "text", "senses": {},
             "objects": [{"id": "album", "canon": "這本相簿是姑姑送的。"},
                         {"id": "scarf", "background": "這是高中同學織的圍巾。"}]}
    packet = dict(character=card, evidence={}, avoid_phrasing=[], scene=scene, state={}, continuity={},
                  recent=[dict(player="昨天你烤蛋糕了？", yining="我昨天烤了蛋糕。")],
                  earlier=[], player="真的假的？")
    review = perspective.speech_review(packet, dict(speech=speech, refs=[], move="speak"))
    assert perspective.actor(packet)["character"]["life"] == review["character"]["life"]
    return review


def vote(view, **kwargs):
    review = dict(personal="none", roles="aligned", answers=[], grounded="present", speech="ok")
    return adjudication.SpeechAudit.model_validate_json(json.dumps({**review, **kwargs}), context=view)


@pytest.mark.parametrize("speech,key,source", [
    ("我也住海邊啊。", "bio", "我住在海邊"),
    ("高中我唱過合唱團。", "past", "讀高中時參加過合唱團"),
    ("我們在書展認識的。", "meeting", "我們在書展認識"),
    ("放假有時去圖書館。", "routine", "放假時有時去圖書館"),
    ("我喜歡收集明信片。", "interests", "收集明信片"),
    ("我姑姑送我的。", "album", "相簿是姑姑送的"),
    ("高中同學織的。", "scarf", "高中同學織的圍巾"),
    ("我们在书展认识的。", "meeting", "我们在书展认识"),
])
def test_life_sources_are_checked_without_player_memory(speech, key, source):
    view = view_for(speech)
    audit = vote(view, life=[[speech, key, source]])
    assert audit.speech == "ok" and audit.life
    assert "life" not in audit.model_dump()
    assert not adjudication.speech_issue(audit, SimpleNamespace(refs=[]),
                                         SimpleNamespace(recall=False, select=[]), {})


@pytest.mark.parametrize("key,source", [
    ("", ""), ("dialogue", "我昨天烤了蛋糕。"), ("voice", "喜歡說自己很會烤蛋糕"),
    ("lines", "我昨天烤了蛋糕。"), ("bio", "我昨天烤了蛋糕。"),
    ("past", "我讀高中時參加過合唱團。"), ("scarf", "這本相簿是姑姑送的。"),
    ("album", "這本相簿是姑姑送的。"), ("e0", "我昨天烤了蛋糕。"),
])
def test_invented_history_cannot_pass_on_a_real_but_irrelevant_source(key, source):
    speech = "我昨天烤了蛋糕。"
    view = view_for(speech)
    view["evidence"] = {"e0": {"actor": "玩家", "玩家原話": speech}}
    audit = vote(view, life=[[speech, key, source]])
    assert audit.speech == "unsupported"
    read = SimpleNamespace(recall=True, select=[])
    line = SimpleNamespace(move="speak", task="", refs=[], speech=speech)
    issue, reason = adjudication.speech_review_result(audit, line, read, {})
    assert issue == "unsupported" and reason in ("life_source", "life_anchor")
    assert not adjudication.needs_stance_check(issue, audit, line, read, {})
    assert not adjudication.present_candidate(line, audit, "真的假的？", [])


def test_evidence_is_bound_to_exact_performance_and_all_claims_are_required():
    speech = "我們在書展認識的。我還幫你買了蛋糕。"
    view = view_for(speech)
    first = ["我們在書展認識的", "meeting", "我們在書展認識"]
    assert vote(view, life=[first, ["我還幫你買了蛋糕", "", ""]]).speech == "unsupported"
    assert vote(view, life=[["我住在海邊", "bio", "我住在海邊"]]).speech == "unsupported"


def test_no_invention_required_for_present_tense_but_omitted_review_is_not_a_vote():
    view = view_for("這樣說，我真的有點想家。")
    assert vote(view, life=[]).speech == "ok"
    with pytest.raises(ValidationError):
        vote(view)
    with pytest.raises(ValidationError):
        vote(view, life=None)
    # Parsing a stored verdict outside of a live call remains supported.
    assert vote(None).life is None


def test_current_edition_limits_prop_proof_to_the_actual_authorised_view():
    # Episode delivery is allowed the canonical prop line, never the incorrect
    # quiz answer in the last column or secrets not present in this snapshot.
    _, _, _, dates = ACTIVE.get()
    first, _, _, distractor = dates.objects["tea_oolong"]
    view = view_for(first)
    view["scene"]["objects"] = [{"id": "tea_oolong", "canon": first}]
    claim = [[first, "tea_oolong", first]]
    assert vote(view, life=claim).speech == "ok"
    view["以寧草稿"]["speech"] = distractor
    assert vote(view, life=[[distractor, "tea_oolong", distractor]]).speech == "unsupported"
    view["以寧草稿"]["speech"] = first
    view["scene"]["objects"] = []
    assert vote(view, life=claim).speech == "unsupported"


def test_no_source_from_examples_or_later_story_revisions():
    card = acting.card()
    card["author"]["lines"] = "我在火星上賣了三年花。"
    before = life_history.character(card, critic=True)
    card["author"]["past"] = "另一個版本才存在的故事。"
    after = life_history.character(card, critic=True)
    assert "lines" not in before["life"]
    assert before["life"]["past"] != after["life"]["past"]


def test_unverified_anecdote_is_rejected_at_the_real_turn_boundary():
    with app() as (client, model):
        original = model._complete
        anecdote = "我去過維也納。"

        async def critic(job):
            row = json.loads(await original(job))
            if job["messages"][0]["content"].startswith(episodes.BOUNDARY + adjudication.SPEECH):
                row["life"] = [[anecdote, "bio", "我去過維也納"]]
            return json.dumps(row)

        model._complete = critic
        trace, frames, _ = ask(client, model, "我每次練琴都很開心。", spoken=anecdote)
        assert trace["error"] == "review_unsupported"
        assert trace["review_attempts"][0]["reason"] == "life_source"
        assert anecdote not in str(frames)
        assert not frames[-1]["memory_refs"] and not frames[-1]["actions"]


@pytest.mark.parametrize("speech,key,accept", [
    ("讀高中時我參加過合唱團。", "past", True),
    ("我們是在書展認識的。", "meeting", True),
    ("姑姑送的相簿。", "album", True),
    ("我參加過合唱團。", "voice", False),
    ("這是姑姑送我的。", "meeting", False),
    ("我昨天烤了蛋糕。", "dialogue", False),
])
def test_source_handles_bind_the_current_view(speech, key, accept):
    view = view_for(speech)
    audit = vote(view, grounded="canon", life=[key])
    assert audit._authored is accept
    assert (audit.speech == "ok") is accept


def test_story_cannot_substitute_for_player_evidence_or_an_unrelated_source():
    text = "我們在書展認識的。"
    view = view_for(text)
    denied = vote(view, grounded="canon", life=[])
    assert denied.speech == "unsupported"
    missing = vote(view, grounded="present", life=[])
    read = SimpleNamespace(recall=False, select=[])
    line = SimpleNamespace(refs=[], history=["meeting"], speech=text)
    assert adjudication.speech_review_result(missing, line, read, {}) == ("unsupported", "life_disagreement")
    assert vote(view, grounded="canon", life=["meeting"], answers=["e0"]).speech == "unsupported"
    view["以寧草稿"]["refs"] = ["e0"]
    assert vote(view, grounded="canon", life=["meeting"]).speech == "unsupported"


def test_only_authored_evidence_can_resolve_an_ambiguous_past_tense_label():
    view = view_for("我讀高中時參加過合唱團。")
    assert "past" in view["character"]["life_keys"]
    assert "lines" not in view["character"]["life_keys"]
    assert vote(view, life=["past"], grounded="memory")._authored
    assert not vote(view, life=[], grounded="memory")._authored
    assert not vote(view, life=["past"], grounded="memory", answers=["e1"])._authored
    view["以寧草稿"]["refs"] = ["e1"]
    assert not vote(view, life=["past"], grounded="memory")._authored


def test_disputed_history_cannot_return_through_a_read_only_or_stance_check():
    text = "記得我當時有參加合唱團。"
    view = view_for(text)
    check = vote(view, life=[])
    line = SimpleNamespace(history=["past"], speech=text, task="", move="speak", refs=[])
    read = SimpleNamespace(recall=True, select=[])
    assert not adjudication.needs_stance_check("unsupported", check, line, read, {})
    assert not adjudication.present_candidate(line, check, "那時呢？", [])
