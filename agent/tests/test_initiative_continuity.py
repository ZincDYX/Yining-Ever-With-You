"""Autonomy uses the same turns, evidence and receipts as a player-initiated reply.

The provider and room are fixtures. These tests check data and decisions at the
API boundaries; naturalness and acceptable timing still require a live client.
"""
import pytest

import test_episodes
from test_episodes import app, ask, command, memories


def observe(c, m, *, move="wait", spoken="", **kw):
    return ask(c, m, "…", source="ambient", who="sensor", move=move, spoken=spoken, **kw)


@pytest.mark.parametrize("delivered", [True, False])
def test_received_and_interrupted_offers_are_distinct_and_do_not_repeat_unheard_words(delivered):
    with app() as (c, m):
        phrase = "想不想聽一小段？"
        _, _, req = observe(c, m, move="offer", spoken=phrase)
        ack = dict(profile_id="case", session_id="session", turn_id=req["turn_id"],
                   complete=delivered, characters=len(phrase) if delivered else 0)
        assert c.post("/v1/presentation", json=ack).json()["accepted"]
        observe(c, m, move="watch")
        prior = m.actor_input["continuity"]["feedback"]["last_spoken"]
        assert prior == dict(move="offer", delivery="delivered" if delivered else "interrupted",
                             later_inputs=[])
        assert (phrase in str(m.actor_input["dialogue"])) == delivered
        ask(c, m, "先讓我自己聽一會兒吧。", spoken="嗯。", receipt=True)
        observe(c, m)
        history = m.actor_input["continuity"]["feedback"]
        assert history["last_spoken"]["later_inputs"] == ["text"]
        assert [choice["move"] for choice in history["recent_choices"]] == ["offer", "watch"]
        assert ["玩家", "先讓我自己聽一會兒吧。"] in m.actor_input["dialogue"]


def test_unplayed_offer_and_changed_sensors_are_not_invented_player_answers(monkeypatch):
    with app() as (c, m):
        observe(c, m, move="offer", spoken="想一起選顏色嗎？")
        original = test_episodes.body

        def moved():
            req = original()
            req["world"]["senses"].update(seat="chair", focus="book_01", held="tea_black")
            return req

        monkeypatch.setattr(test_episodes, "body", moved)
        observe(c, m, move="watch")
        feedback = m.packet["continuity"]["feedback"]
        assert set(feedback["changed"]) == {"seat", "focus", "held"}
        assert feedback["last_spoken"] == dict(move="offer", delivery="pending", later_inputs=[])
        assert not m.actor_input["dialogue"] and not m.actor_input["evidence"]
        observe(c, m)
        assert not m.packet["continuity"]["feedback"]["changed"]
        assert not memories(c)
        assert len(m.actor_input["continuity"]["feedback"]["recent_choices"]) == 2


def test_evidence_and_due_task_cross_dates_without_carrying_session_feedback(tmp_path):
    path = tmp_path / "later.db"
    with app(path) as (c, m):
        ask(c, m, "我的烏龜叫沙漏。", facts=[["烏龜", "名字", "沙漏", "add", ""]],
            plan=["propose", "", "問烏龜的近況", "有機會見面", 2])
        ask(c, m, "這次是我騙了你，我在跟別人交往。", event="betrayal", spoken="我想冷靜一下。")
        observe(c, m, move="watch")
        command(c, 1, "end")
    with app(path, 2) as (c, m):
        trace, _, _ = observe(c, m, day=2, move="offer", spoken="最近小傢伙還好嗎？",
                              plan=["pursue", "g0", "", "", 2], task="g0", receipt=True)
        assert not trace["error"]
        context = m.actor_input["continuity"]
        cues = context["attention"]
        assert not context["feedback"]["recent_choices"]
        assert m.actor_input["evidence"][cues["life"][0]]["value"] == "沙漏"
        assert m.actor_input["evidence"][cues["unresolved"][0]]["event"] == "betrayal"
        assert m.actor_input["initiative"]["plan"] == dict(progress="pursue", task="g0")
        observe(c, m, day=2)
        assert not m.actor_input["continuity"]["opportunities"]


@pytest.mark.parametrize("notes,approved", [(False, True), (True, False)])
def test_reader_cannot_pass_an_unapproved_intention_to_actor(notes, approved):
    with app(notes=notes) as (c, m):
        observe(c, m, approved=approved, plan=["propose", "", "把鋼筆拿去修", "明天", 2])
        assert m.actor_input["initiative"]["plan"] == {}
        assert "把鋼筆拿去修" not in str(m.actor_input)
        observe(c, m)
        assert not m.actor_input["continuity"]["opportunities"]


def test_unavailable_plan_does_not_advance_on_an_unrelated_delivery():
    with app() as (c, m):
        ask(c, m, "過兩天再聊展覽。", plan=["propose", "", "問展覽的事", "展覽開幕", 3])
        trace, _, _ = observe(c, m, move="speak", spoken="我想再坐一會。",
                              plan=["pursue", "g0", "", "", 1], task="g0", receipt=True)
        assert trace["plan_check"] == "unapproved_task"
        assert not m.actor_input["initiative"]["plan"]
        observe(c, m)
        assert m.actor_input["continuity"]["opportunities"]["g0"]["attempts"] == 0


@pytest.mark.parametrize("request_text,move", [
    ("陪我坐著，讓我緩一下。", "wait"),
    ("我還想自己看看剛才那頁。", "watch"),
    ("剛才聊到一半的事，妳想接著說嗎？", "speak"),
])
def test_reconsideration_retains_dialogue_and_the_independent_reviewer(request_text, move):
    import json
    from yining_agent import episodes

    with app() as (client, model):
        ask(client, model, request_text, spoken="我聽見了。", receipt=True)
        original = model._complete
        checks = []

        async def audit(job):
            output = await original(job)
            if episodes.INITIATIVE_REVIEW in job["messages"][0]["content"]:
                checks.append(json.loads(job["messages"][-1]["content"]))
                if len(checks) == 1:
                    model.line.update(speech="我想接著談。" if move == "speak" else "", move=move)
                    return json.dumps(dict(json.loads(output), speech="unsupported"))
            return output

        model._complete = audit
        trace, frames, _ = observe(client, model, move="offer", spoken="我們明明約好了。")
        assert trace["initiative_reconsidered"] and not trace["error"]
        assert len(checks) == 2
        assert checks[0]["initiative_review"] == checks[1]["initiative_review"]
        assert checks[0]["dialogue"] == checks[1]["dialogue"] == model.actor_input["dialogue"]
        assert ["玩家", request_text] in checks[1]["dialogue"]
        assert frames[-1]["initiative"] == move and not frames[-1]["actions"]
        assert "明明約好" not in str(frames[-1])


def test_failed_background_review_stays_silent_without_hiding_the_failure():
    with app() as (c, m):
        trace, frames, _ = observe(c, m, move="speak", spoken="你答應過我了。", verdict="unsupported",
                                   plan=["propose", "", "稀奇的計畫", "下次", 2])
        assert trace["error"] and trace["initiative_failure"]
        assert frames[-1]["provider"].startswith("fallback:")
        assert frames[-1]["initiative"] == "wait" and not frames[-1]["speech_before"]
        assert not frames[-1]["actions"] and not memories(c)
        trace, frames, _ = ask(c, m, "你有聽到嗎？", spoken="有啊。")
        assert not trace["error"] and frames[-1]["speech_before"] == "有啊。"
        assert not m.actor_input["continuity"]["opportunities"]


def test_player_handoff_is_an_interaction_even_on_the_ambient_channel(monkeypatch):
    original = test_episodes.body

    def handoff():
        req = original()
        req["world"]["senses"].update(partner_held="tea_black", handed="tea_black")
        return req

    monkeypatch.setattr(test_episodes, "body", handoff)
    with app() as (c, m):
        trace, frames, _ = observe(c, m, move="speak", spoken="我早就喝完了。", verdict="unsupported")
        assert trace["error"] and trace["policy"] == "handoff"
        assert not trace.get("initiative_failure")
        assert frames[-1]["provider"].startswith("fallback:") and frames[-1]["speech_before"]
        assert not frames[-1]["actions"]
