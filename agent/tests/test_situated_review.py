"""Focused contract checks with staged model output and in-memory evidence."""
from datetime import timedelta

import pytest

from test_api import feedback
from test_episodes import app, ask, memories
from test_memory_continuity import request
from yining_agent import perspective
from yining_agent.contracts import CATALOG
from yining_agent.memory import MemoryStore
from yining_agent.memory.context import directory
from yining_agent.memory.ledger import Assertion, apply


@pytest.mark.parametrize("action,recall,target", [("recommend", True, ""), ("point_at", False, "tea_black")])
@pytest.mark.parametrize("permission,text", [
    ("decline", "我平常愛喝什麼？只說答案，不要指杯子。"),
    ("character", "我知道自己的口味，想問的是妳自己愛喝什麼？"),
])
def test_conflicting_recommendation_votes_do_not_authorize_a_prop(permission, text, action, recall, target):
    with app() as (client, model):
        ask(client, model, "我常喝紅茶。", facts=[("我", "飲料", "紅茶", "add", "", "drink")])
        # A valid citation and a generic action vote do not override the
        # independent decision about choosing based on the player's taste.
        model.secondary = dict(action=True, preference_request=permission)
        trace, frames, _ = ask(client, model, text, action=action, target=target, who="question",
                               grounded="memory", spoken="你喝紅茶。", recall=recall, refs=["e0"])
        assert trace["preference_request"] == permission
        assert not frames[-1]["actions"]


@pytest.mark.parametrize("participants,accepted", [(["player", "yining"], True), (["yining"], False)])
def test_follow_up_about_shared_action_requires_both_participants(participants, accepted):
    with app() as (client, model):
        _, frames, req = ask(client, model, "能翻翻第二本嗎？", action="inspect", target="book_02",
                             spoken="我翻開看看。")
        result = feedback(frames[-1], participants=participants)
        result.update(profile_id=req["profile_id"], session_id=req["session_id"])
        assert client.post("/v1/actions/results", json=result).json()["status"] == "succeeded"
        answer = CATALOG["book_02"].name + "。"
        _, frames, _ = ask(client, model, "剛才我們一起看了哪本？", who="question", recall=True,
                           grounded="present", refs=["e0"], spoken=answer)
        # A solo action can succeed without creating a shared memory handle.
        shared = [r for r in model.packet["evidence"].values() if r.get("shared")]
        assert [r["target"] for r in shared] == (["book_02"] if accepted else [])
        assert (frames[-1]["speech_before"] == answer) == accepted
        assert bool(frames[-1]["memory_refs"]) == accepted
        assert not frames[-1]["actions"]


def test_new_temporary_choice_never_exposes_an_obsolete_override_as_available():
    store = MemoryStore(":memory:")
    now = store.now()
    store.clock = lambda: now
    with store.transaction() as db:
        for index, (op, value) in enumerate([("add", "紅茶"), ("temporary", "水"), ("temporary", "綠茶")]):
            claim = Assertion("我", "飲品", value, op, category="drink")
            assert apply(store, db, request(index, f"我喝{value}"), claim, True) in ("ADD", "UPDATE")

        def check(expected):
            rows = store.context(db, "case")
            view = directory(db, "case", rows, "平常和現在各喝什麼？", 1, True, now)
            shown = perspective.views(view.evidence)
            assert {r["value"] for r in shown.values()} == set(expected)
            for key, row in shown.items():
                periods = set(row["valid_for"])
                assert periods == expected[row["value"]]
                for period in ("first", "former", "usual", "current"):
                    assert (key in view.eligible(period, 0)) == (period in periods)

        check({"紅茶": {"first", "usual"}, "綠茶": {"current"}})
        now += timedelta(seconds=store.policy.temporary_seconds)
        check({"紅茶": {"first", "usual", "current"}})


def test_failed_inspection_is_context_not_permission_to_retry():
    with app() as (client, model):
        _, frames, req = ask(client, model, "陪我看第一本吧。", action="inspect", target="book_01",
                             spoken="來，一起翻。", receipt=True)
        receipt = feedback(frames[-1], status="failed")
        receipt.update(profile_id=req["profile_id"], session_id=req["session_id"])
        assert client.post("/v1/actions/results", json=receipt).json()["status"] == "failed"
        model.secondary = dict(action=False)
        _, frames, _ = ask(client, model, "剛剛沒看成對吧？", who="question", action="inspect",
                           target="book_01", spoken="嗯，剛才沒看成。")
        assert not frames[-1]["actions"]
        assert not [r for r in memories(client) if r["kind"] == "episode" and r.get("observation")]
        model.secondary = dict(action=True)
        _, frames, _ = ask(client, model, "那現在再一起翻第一本。", action="inspect", target="book_01",
                           spoken="好，這次慢慢看。")
        assert model.review_input["prior_outcomes"] == [dict(action="inspect", target="book_01", status="failed")]
        assert [(a["type"], a["target_id"]) for a in frames[-1]["actions"]] == [("inspect", "book_01")]


@pytest.mark.parametrize("who,text", [
    ("question", "阿安以前是不是同時交往過兩個人？"),
    ("other", "阿安說自己同時交往了兩個人。"),
    ("hypothetical", "假設有人同時交往兩個人。"),
])
def test_even_whole_text_cannot_turn_a_non_self_report_into_new_betrayal(who, text):
    with app() as (client, model):
        recall = who == "question"
        model.arbitration = dict(event="betrayal", quote=text, agent="player", recipient="yining")
        model.stance = dict(stance="abstention", answerable=False, quote="這我不清楚。")
        trace, _, _ = ask(client, model, text, event="betrayal", who=who, recall=recall,
                          update={"confidence": .8}, spoken="這我不清楚。" if recall else "這樣啊。",
                          grounded="unknown" if recall else "present")
        assert not trace.get("event_corroborated")
        assert not [r for r in memories(client) if r["kind"] == "relationship" and r["value"] == "betrayal"]
