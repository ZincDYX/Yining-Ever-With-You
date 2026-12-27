"""A model draft never grants itself a write, a resolved event or an actuator."""
import asyncio
import json

import pytest

from test_episodes import app, ask, memories
from yining_agent import adjudication, episodes
from yining_agent.review_stream import ReviewStream
from yining_agent.turn_proposal import PASSIVE, JointStream


def proposal(phrase, **kwargs):
    return dict(speech=phrase, refs=[], move="speak", face="relaxed", strength=.54,
                tone="gentle", gesture="nod", gaze="player", **kwargs)


def plain(phrase, **extra):
    return dict(affection_target="none", reliability=0, appraisal=[3, 2, 8, 0, 4, 2, 0, 0],
                feeling=[2, 0, 0, 0, 1, 0, 0, 1], delivery=proposal(phrase), **extra)


def test_joint_passive_includes_blind_source_check_and_cannot_grant_side_effects():
    with app() as (client, model):
        calls = []
        send = model._complete

        async def complete(job):
            msg = job["messages"][0]["content"]
            calls.append(msg)
            if msg.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                return json.dumps(dict(personal="none", roles="aligned", grounded="present", speech="ok",
                                       answers=[], life=[], passive=True, coherent=True))
            return await send(job)

        model._complete = complete
        msg = "那就安靜一會兒吧。"
        tr, frames, _ = ask(client, model, "就這樣待著好舒服。", update=plain(msg))
        assert not tr["error"] and tr["audit_mode"] == "passive"
        assert len(calls) == 3 and model.requests == 0
        assert set(model.source_view) == {"player", "source_units"}
        assert not frames[-1]["actions"] and not frames[-1]["memory_refs"]
        assert frames[-1]["speech_before"] == msg
        assert not [m for m in memories(client) if m["kind"] != "reflection"]


@pytest.mark.parametrize("key,value", [
    ("action", "inspect"), ("reliability", 2), ("target", "book_01"),
    ("plan", ["propose", "", "聊一聊", "下次", 2]),
])
def test_authority_requires_separate_input_review(key, value):
    with app() as (client, model):
        tr, frames, _ = ask(client, model, "等一下喔。", update={**plain("好。"), key: value})
        assert tr["audit_mode"] == "independent" and model.review_input
        assert model.review_input["candidate"][key] == value


def test_reclassification_invalidates_old_affect_and_spoken_draft():
    with app() as (client, model):
        text = "我明明答應今天要來，結果故意放你鴿子了。"
        model.secondary = {"event": "breach"}
        model.arbitration = dict(event="breach", agent="player", recipient="yining", quote=text)
        update = plain("我好開心。")
        update["feeling"] = [9, 0, 0, 0, 0, 0, 0, 0]
        actual = "那你讓我等了多久？"
        trace, frames, _ = ask(client, model, text, update=update, spoken=actual)
        assert trace["assessment"] == "reclassified" and trace["consistency"] == "rebind"
        assert frames[-1]["speech_before"] == actual and model.requests == 1
        assert model.actor_input["confirmed_decision"]["emotion"]["joy"] == -4
        assert trace["story_event"] == "breach"


def test_isolated_disclosure_cannot_inherit_an_old_event_from_the_reviewer():
    with app() as (client, model):
        model.request = "recommend"
        original = model._complete

        async def split(job):
            raw = await original(job)
            if job["messages"][0]["content"].startswith(episodes.BOUNDARY + adjudication.SPEECH):
                return json.dumps({**json.loads(raw), "request": "recommend"})
            return raw

        model._complete = split
        tr, frames, _ = ask(client, model, "我現在喜歡喝紅茶。",
                            facts=[["我", "飲品偏好", "紅茶", "add", "", "drink"]],
                            update=plain("紅茶啊。"))
        assert tr["operation"] == "ADD" and not tr["error"] and not frames[-1]["actions"]


def test_joint_stream_retry_wipes_speculation():
    async def run():
        seen = []
        class Overlap:
            def observe_reading(self, row):
                return True

            def observe_voice(self, row):
                return True

            def reset(self):
                seen.append("reset")

        async def pieces():
            yield json.dumps({"delivery": proposal("你好")})

        reader = ReviewStream({"appraisal"}, None)
        async with JointStream(reader, Overlap()) as stream:
            await stream.consume(pieces())
            assert stream.line.speech == "你好"
            await stream.discard_partial()
            assert stream.line is None and seen == ["reset"]

    asyncio.run(run())


def test_incoherent_social_draft_is_regenerated_after_independent_input_check():
    with app() as (client, model):
        send = model._complete

        async def review(job):
            if job["messages"][0]["content"].endswith(PASSIVE):
                return json.dumps(dict(personal="none", roles="aligned", grounded="present", speech="ok",
                                       answers=[], life=[], passive=True, coherent=False))
            return await send(job)

        model._complete = review
        actual = "那就再坐一下。"
        trace, frames, _ = ask(client, model, "這裡很安靜。", update=plain("太令人激動了。"), spoken=actual)
        assert trace["consistency"] == "rebind"
        assert frames[-1]["speech_before"] == actual and model.requests == 1


@pytest.mark.parametrize("event", ["betrayal", "breakup", "breach"])
def test_rejected_event_cannot_persist_as_trust_or_actor_goal(event):
    with app() as (client, model):
        model.secondary = {"event": "none"}
        update = {**plain("我不想再見到你。"), "reliability": -7,
                  "mind": ["他拋棄我了", "不再往來", ""]}
        trace, frames, _ = ask(client, model, "我在說昨天讀到的故事。", event=event, update=update)
        assert trace["assessment"] == "unconfirmed_event"
        bound = model.actor_input["confirmed_decision"]
        assert bound["event"] == "none" and not bound["emotion"] and not bound["goal"]
        assert frames[-1]["speech_before"] != update["delivery"]["speech"]


@pytest.mark.parametrize("valid", [True, False])
def test_invented_premise_cannot_reach_admission_actor_or_judge(valid):
    with app() as (client, model):
        old = "那次展覽，我想不起來了。"
        answer = "我有點拿不準。"
        model.stance = dict(stance="abstention", quote=old, answerable=False,
                            assumed_context="那次展覽")
        original = model._complete
        reviews = []

        async def check(job):
            if job["messages"][0]["content"].startswith(episodes.BOUNDARY + adjudication.ADMISSION):
                view = json.loads(job["messages"][-1]["content"])
                reviews.append(view)
                return json.dumps(dict(quote=answer, uncertainty_only=True, fact_free=valid))
            return await original(job)

        model._complete = check
        tr, frames, _ = ask(client, model, "我們當時看展覽的門票是多少？", who="question",
                            grounded="unknown", recall=True, spoken=answer, update={**plain(old), "reliability": 1})
        assert reviews == [{"speech": answer}]
        assert not {"player_profile", "confirmed_decision", "玩家剛說", "state", "scene"} & model.actor_input.keys()
        assert not frames[-1]["actions"] and not frames[-1]["memory_refs"]
        assert bool(tr["error"]) != valid
        assert (frames[-1]["speech_before"] == answer) == valid


@pytest.mark.parametrize("second_confidence, saved", [(.99, True), (.49, False)])
def test_uncertain_interpretation_requires_new_fact_read_and_source_review(second_confidence, saved):
    with app() as (client, model):
        original = model._complete
        claims = [["我", "筆袋顏色", "淺綠色", "add", "", "attribute"]]
        model.secondary = dict(subjects={"0": "我"}, spans={"0": "我的筆袋是淺綠色"})

        async def reread(job):
            if job["messages"][0]["content"].startswith(episodes.READ):
                data = json.loads(job["messages"][-1]["content"])
                if "invalid" in data:
                    return json.dumps(dict(who="self", new_facts=claims, confidence=second_confidence))
            return await original(job)

        model._complete = reread
        trace, _, _ = ask(client, model, "我的筆袋是淺綠色。", facts=claims, update={"confidence": .53})
        assert trace["coverage_retry"] and bool(trace.get("coverage_recovered")) == saved
        assert bool(trace["fact_results"]) == saved


@pytest.mark.parametrize("presentation", ["voice", "unspecified"])
def test_independent_permission_limits_even_unanimous_downstream_votes(presentation):
    with app() as (client, model):
        ask(client, model, "我平常喝烏龍茶。", facts=[("我", "飲料", "烏龍茶", "add", "", "drink")])
        model.source_vote = dict(owner="player", owner_words="我", presentation=presentation)
        model.secondary = dict(action=True, preference_request="choose")
        trace, frames, _ = ask(client, model, "我常喝的那杯叫什麼？", who="question",
                               action="recommend", grounded="memory", spoken="烏龍茶。", recall=True, refs=["e0"])
        assert not frames[-1]["actions"] and frames[-1]["memory_refs"]
        assert trace["presentation_request"] == presentation
        assert set(model.source_view) == {"player", "source_units"}


def test_query_cannot_use_another_owners_only_record_even_if_actor_and_auditor_agree():
    with app() as (client, model):
        ask(client, model, "阿鏡的鋼筆是銀色。", facts=[("阿鏡", "鋼筆顏色", "銀色", "add", "")])
        model.source_vote = dict(owner="player", owner_words="我的", presentation="voice")
        trace, frames, _ = ask(client, model, "我的鋼筆是什麼顏色？", who="question",
                               grounded="memory", spoken="銀色。", recall=True, refs=["e0"])
        assert trace["source_owner"] == "player"
        assert not frames[-1]["memory_refs"] and frames[-1]["speech_before"] != "銀色。"


def test_independent_disclosure_flag_can_only_ask_for_reextraction():
    with app() as (client, model):
        model.source_vote = dict(owner="unclear", presentation="unspecified", disclosures=["u0"])
        trace, _, _ = ask(client, model, "今天做了一件新東西。")
        assert trace["source_gap"] and trace["coverage_retry"] and not trace["fact_results"]
        assert trace["overlapped_extraction"]


@pytest.mark.parametrize("recall", [False, True])
def test_recommendation_cannot_spend_another_persons_preference(recall):
    with app() as (client, model):
        ask(client, model, "我愛紅茶。", facts=[("我", "飲料", "紅茶", "add", "", "drink")])
        model.source_vote = dict(owner="other", owner_words="小珂", presentation="show")
        model.secondary = dict(action=True, preference_request="choose")
        trace, frames, _ = ask(client, model, "替小珂選她最喜歡的那杯吧。", who="question",
                               action="recommend", grounded="memory", spoken="她最喜歡紅茶。", recall=recall, refs=["e0"])
        assert trace["source_owner"] == "other"
        assert not frames[-1]["actions"] and not frames[-1]["memory_refs"]
        assert frames[-1]["speech_before"] != "她最喜歡紅茶。"


def test_rejection_record_keeps_both_causes_without_copying_dialogue():
    with app() as (client, model):
        text, draft = "說說你今天的心情。", "你昨天送了我一條手帕。"
        trace, _, _ = ask(client, model, text, spoken=draft, verdict="unsupported")
        reviews = trace["review_attempts"]
        assert [r["reason"] for r in reviews] == ["model_veto", "model_veto"]
        assert all(r["issue"] == "unsupported" for r in reviews)
        assert text not in str(reviews) and draft not in str(reviews)
