"""A room object can be the result of a recommendation, never its evidence."""
import json

import pytest

from yining_agent import adjudication, episodes

from test_episodes import app, ask, memories


@pytest.mark.parametrize("question,guess", [
    ("照我的偏好選一本給我吧", "你最喜歡畫冊。"),
    ("能按我的音樂口味挑一樣嗎？", "我猜你喜歡搖滾。"),
])
def test_unmarked_recommendation_cannot_use_visible_objects_as_history(question, guess):
    with app() as (client, model):
        model.stance = dict(stance="assertion", quote=guess, answerable=False, candidate=guess)
        trace, frames, _ = ask(client, model, question, action="recommend", recall=False,
                               grounded="present", spoken=guess, who="question")
        assert trace["error"] == "review_unsupported" and trace["evidence_free_repair"]
        assert not frames[-1]["actions"] and guess not in frames[-1]["speech_before"]
        assert not model.actor_input["evidence"] and not model.actor_input["scene"]["objects"]
        assert not model.actor_input["character"] and model.actor_input["玩家剛說"] == question
        assert not [m for m in memories(client) if m["kind"] == "preference"]


def test_honest_uncertainty_never_authorizes_a_recommendation():
    with app() as (client, model):
        words = "我現在有點想不起來了。"
        model.stance = dict(stance="abstention", quote=words, answerable=False)
        trace, frames, _ = ask(client, model, "你幫我選我最愛的點心。", action="recommend",
                               recall=False, grounded="unknown", spoken=words, who="question")
        assert not trace["error"] and trace["abstention_verified"]
        assert not frames[-1]["actions"] and frames[-1]["speech_before"] == words

@pytest.mark.parametrize("intent,quote,immediate,points", [
    ("choose", "幫我挑一杯", True, True),
    ("recall", "幫我挑一杯", True, False),
    ("choose", "給我一份", True, False),
    ("choose", "幫我挑一杯", False, False),
])
def test_split_vote_needs_an_independent_request(intent, quote, immediate, points):
    with app() as (client, model):
        ask(client, model, "我最愛紅茶。", facts=[("我", "飲料", "紅茶", "add", "", "drink")])
        send = model._complete

        async def adjudicate(job):
            system, packet = [m["content"] for m in job["messages"]]
            if system.startswith(episodes.BOUNDARY + adjudication.GESTURE):
                assert json.loads(packet) == {"player": "請按我的喜好幫我挑一杯。"}
                return json.dumps(dict(intent=intent, quote=quote, immediate=immediate))
            raw = await send(job)
            if system.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                return json.dumps({**json.loads(raw), "request": "recommend"})
            return raw

        model._complete = adjudicate
        trace, frames, _ = ask(client, model, "請按我的喜好幫我挑一杯。", who="question",
                               spoken="你喜歡紅茶。", grounded="memory", recall=True, refs=["e0"])
        assert not trace["error"] and trace["gesture_confirmed"] is points
        assert [a["target_id"] for a in frames[-1]["actions"]] == (["tea_black"] if points else [])


@pytest.mark.parametrize("span,kind", [
    ("今天我只想喝綠茶", "temporary"),
    ("今天我只想喝別的", "add"),
    ("綠茶", "add"),
])
def test_limit_requires_player_quote_and_bound_value(span, kind):
    with app() as (client, model):
        model.secondary = dict(subjects={"0": "我"}, spans={"0": "今天我只想喝綠茶"}, temporary={"0": span})
        trace, _, _ = ask(client, model, "今天我只想喝綠茶。", facts=[("我", "飲品", "綠茶", "add", "", "drink")])
        assert trace["claim_scopes"] == [kind]
        preference, = [m for m in memories(client) if m["kind"] == "preference"]
        assert bool(preference.get("expires_at")) == (kind == "temporary")


@pytest.mark.parametrize("question,allow", [
    ("你知道我喜歡什麼嗎？照我的口味挑一杯吧。", True),
    ("還記得嗎? 可以幫我選嗎?", True),
    ("假設我這樣問？幫我選一杯。", False),
    ("朋友說「我喜歡什麼？幫我挑一杯」", False),
])
def test_questions_and_requests_are_independent(question, allow):
    with app() as (client, model):
        ask(client, model, "我最愛水。", facts=[("我", "飲料", "水", "add", "", "drink")])
        _, frames, _ = ask(client, model, question, action="recommend", who="question",
                           spoken="我記得你喜歡水。", refs=["e0"], grounded="memory", recall=True)
        assert bool(frames[-1]["actions"]) == allow


def test_denied_recommendation_does_not_turn_a_statement_into_a_recall_question():
    with app() as (client, model):
        model.secondary = {"action": False}
        model.request = "none"
        trace, frames, _ = ask(client, model, "我喜歡紅茶。", action="recommend", recall=False,
                               spoken="那下回一起泡吧。", facts=[("我", "飲品", "紅茶", "add", "")])
        assert not trace["error"] and not trace["repairs"] and trace["fact_results"] == ["ADD"]
        assert not frames[-1]["actions"]
