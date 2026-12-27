"""A physical choice requires its own proof, even when the wording failed review."""
import pytest

from test_api import feedback
from test_episodes import app, ask


@pytest.mark.parametrize("channel", ["text", "asr"])
@pytest.mark.parametrize("item,target", [("紅茶", "tea_black"), ("烏龍茶", "tea_oolong")])
def test_only_observed_choice_is_narrated(channel, item, target):
    with app() as (client, model):
        ask(client, model, f"我最喜歡{item}。", facts=[("我", "飲料", item, "add", "", "drink")])
        model.source_vote = dict(owner="player", owner_words="我", presentation="show")
        model.secondary = dict(action=True, preference_request="choose")
        trace, frames, req = ask(client, model, "指出我最喜歡的飲品好嗎？", who="question",
                                 action="recommend", source=channel, refs=["e0"],
                                 spoken="昨天我們一起喝過。", verdict="unsupported")
        plan = frames[-1]
        assert trace["action_check"] == "independent_choice" and trace["receipt_only"]
        assert trace["repairs"] == 0 and not plan["speech_before"]
        assert len(plan["memory_refs"]) == 1
        assert [a["target_id"] for a in plan["actions"]] == [target]
        result = feedback(plan)
        result.update(profile_id=req["profile_id"], session_id=req["session_id"])
        receipt = client.post("/v1/actions/results", json=result).json()
        assert receipt["status"] == "succeeded" and item in receipt["speech_after"]
        assert "昨天" not in receipt["speech_after"]


@pytest.mark.parametrize("change", [
    "other", "voice", "unknown", "not_authorized", "not_choice", "disagree", "old", "wrong_target",
])
def test_rejected_words_do_not_confer_permission(change):
    with app() as (client, model):
        ask(client, model, "我最喜歡紅茶。", facts=[("我", "飲料", "紅茶", "add", "", "drink")])
        model.source_vote = dict(owner="other" if change == "other" else "player", owner_words="我",
                                 presentation={"voice": "voice", "unknown": "unspecified"}.get(change, "show"))
        model.secondary = dict(action=change != "not_authorized",
                               preference_request="recall" if change == "not_choice" else "choose")
        update = {"disagree": {"select": []}, "old": {"period": "former"}}.get(change)
        trace, frames, _ = ask(client, model, "指一下我喜歡的那一個。", who="question", action="recommend",
                               target="tea_oolong" if change == "wrong_target" else "", refs=["e0"],
                               update=update, spoken="上週我就看過了。", verdict="unsupported")
        assert not trace.get("receipt_only") and not frames[-1]["actions"]
