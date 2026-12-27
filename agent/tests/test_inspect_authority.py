"""A hallucinated aside never supplies an actuator target or a memory."""
import json
from types import SimpleNamespace as NS

import pytest

from yining_agent.resolution import independent_inspection
from yining_agent import adjudication, episodes, life_history
from yining_agent.source_scope import SourceScope

from test_api import feedback
from test_episodes import app, ask, memories


@pytest.mark.parametrize("which,change", [
    ("source", dict(presentation="voice")),
    ("source", dict(presentation="unspecified")),
    ("source", dict(question="prop")),
    ("source", dict(owner="character")),
    ("source", dict(owner="mixed")),
    ("source", dict(disclosures=["一项事实"])),
    ("source", dict(questions=[("memory", "上次呢"), ("other", "里面呢")])),
    ("read", dict(target="another")),
    ("read", dict(recall=True)),
    ("read", dict(who="other")),
    ("read", dict(action="point_at")),
    ("review", dict(roles="swapped")),
    ("review", dict(execution="inspect@another")),
    ("review", dict(execution="inspect@album")),
    ("decision", dict(event="promise")),
    ("line", dict(refs=["e4"])),
])
def test_view_permission_is_independent_and_bounded(which, change):
    req = NS(input=NS(source="text", text="一起看看封面吧。"))
    spec = dict(
        read=NS(who="self", confidence=.97, recall=False, event="none", facts=[], select=[],
                link="", action="inspect", target="album"),
        source=NS(question="other", presentation="show", questions=[], owner="unclear", owner_words="",
                  disclosures=[], premise=""),
        line=NS(refs=[], task=""),
        review=NS(request="none", answers=[], speech="unsupported", roles="aligned", execution=""),
        decision=NS(action=NS(type="inspect", target_id="album"), accepted=[], links=[], event=None))
    assert independent_inspection(req, **spec)
    vars(spec[which]).update(change)
    assert not independent_inspection(req, **spec)


def track_inspection(model, text, **change):
    calls = []
    original = model._complete

    async def independent(job):
        policy, raw = [message["content"] for message in job["messages"]]
        if policy.startswith(episodes.BOUNDARY + adjudication.INSPECTION):
            view = json.loads(raw)
            assert set(view) == {"player", "available"} and view["player"] == text
            calls.append(view)
            vote = dict(target="book_01", quote=text, immediate=True, sole_request=True, unconditional=True)
            return json.dumps({**vote, **change})
        if policy.startswith(episodes.BOUNDARY + life_history.CLAIM_REVIEW):
            return json.dumps(dict(parts=[[json.loads(raw)["speech"], "current", "", ""]],
                                   unsupported_premise=False))
        return await original(job)

    model._complete = independent
    return calls


@pytest.mark.parametrize("change,expected", [
    ({}, True), ({"target": "book_02"}, False), ({"quote": "第一本書"}, False),
    ({"immediate": False}, False), ({"sole_request": False}, False), ({"unconditional": False}, False),
])
def test_low_confidence_named_request_needs_whole_utterance_and_exact_object(change, expected):
    text = "请和我一起看第一本书。"
    with app() as (client, model):
        model.source_vote = dict(owner="unclear", presentation="show")
        track_inspection(model, text, **change)
        tr, frames, _ = ask(client, model, text, action="inspect", target="book_01", who="question",
                            spoken="一起看吧。", update={"confidence": .78})
        # Mentioning an object is an observation even when the gesture is
        # rejected. A shared experience needs an actual Unity receipt.
        episodes_before_receipt = [r for r in memories(client) if r["kind"] == "episode"]
        assert [(r["key"], r["source_kind"]) for r in episodes_before_receipt] == [
            ("asked_about", "room_topic")
        ]
        assert bool(tr.get("receipt_only")) is expected
        assert bool(frames[-1]["actions"]) is expected
        if expected:
            assert frames[-1]["actions"][0]["target_id"] == "book_01"


def test_an_invited_actor_does_not_imply_a_question_about_her_past():
    vote = SourceScope(owner="character", owner_words="你", presentation="show")
    assert vote.grounded("你陪我看看那幅画吧。").question == "other"
    query = vote.model_copy(update={"questions": [("setting", "你学过画画吗")]})
    assert query.grounded("一起看画，你学过画画吗？").question == "biography"
    assert vote.model_copy(update={"premise": "在国外时"}).grounded("你在国外时呢？").premise == "在国外时"


@pytest.mark.parametrize("topic", ["other", "biography"])
@pytest.mark.parametrize("channel", ["text", "asr"])
def test_conflicting_addressee_and_failed_aside_do_not_erase_a_verified_command(topic, channel):
    text = "请你陪我看看第一本书。"
    with app() as (client, model):
        model.source_vote = dict(owner="character", owner_words="你", question=topic,
                                 presentation="request_display")
        calls = track_inspection(model, text)
        tr, frames, req = ask(client, model, text, source=channel, action="inspect", target="book_01",
                              spoken="這是我去年去旅行時買的。", verdict="unsupported")
        assert len(calls) == 1 and tr["action_authorized"] and tr["receipt_only"]
        assert tr["action_check"] == "literal_inspection" and tr["repairs"] == 0
        assert [a["target_id"] for a in frames[-1]["actions"]] == ["book_01"]
        assert not frames[-1]["speech_before"]
        assert all(m["kind"] == "reflection" or m["key"] == "asked_about" for m in memories(client))
        status = "succeeded" if channel == "text" else "failed"
        result = feedback(frames[-1], status=status)
        result.update(profile_id=req["profile_id"], session_id=req["session_id"])
        assert client.post("/v1/actions/results", json=result).json()["status"] == status
        records = memories(client)
        assert any(m["kind"] == "episode" and m["key"] != "asked_about" for m in records) == (status == "succeeded")
        assert "旅行" not in str(records)


@pytest.mark.parametrize("change", [
    dict(target="book_02"), dict(quote="第一本书"), dict(immediate=False),
    dict(sole_request=False), dict(unconditional=False),
])
def test_failed_blind_review_also_revokes_the_original_conflicting_command(change):
    text = "请你陪我看看第一本书。"
    with app() as (client, model):
        model.source_vote = dict(owner="character", owner_words="你", presentation="show")
        calls = track_inspection(model, text, **change)
        tr, frames, _ = ask(client, model, text, action="inspect", target="book_01")
        assert len(calls) == 1 and tr["action_authorized"]
        assert not frames[-1]["actions"] and not tr.get("receipt_only")


@pytest.mark.parametrize("text,source", [
    ("你来看看第一本书和第二本书。", {}),
    ("你来看看第二本书。", {}),
    ("一起看看第二本书吧。", dict(owner="unclear", owner_words="")),
    ("一起翻翻第一本书和第二本书。", dict(owner="unclear", owner_words="")),
    ("请你看第一本书，不要动手。", dict(presentation="explicit_veto", veto_words="不要动手")),
    ("你在巴黎时读过第一本书吗？", dict(question="biography", premise="在巴黎时")),
    ("第一本书是你买的吗？", dict(question="prop")),
    ("你看看我姐姐的第一本书吧。", dict(owner="third_party", owner_words="我姐姐")),
    ("你看看你和我上回借的第一本书。", dict(owner="mixed", owner_words="你和我")),
])
def test_veto_question_conflicting_identity_or_owner_cannot_be_overridden(text, source):
    with app() as (client, model):
        model.source_vote = dict(dict(owner="character", owner_words="你", presentation="show"), **source)
        calls = track_inspection(model, text)
        tr, frames, _ = ask(client, model, text, action="inspect", target="book_01")
        assert not calls and not frames[-1]["actions"] and not tr.get("receipt_only")


@pytest.mark.parametrize("presentation", ["show", "unspecified"])
def test_one_spoken_question_cannot_be_silently_replaced_by_an_inspection(presentation):
    text = "一起看第一本书，你喜欢哪一页？"
    with app() as (client, model):
        model.source_vote = dict(owner="unclear", question="other", presentation=presentation,
                                 questions=[["other", "你喜欢哪一页"]])
        calls = track_inspection(model, text)
        tr, frames, _ = ask(client, model, text, action="inspect", target="book_01", verdict="missing")
        assert not calls and not frames[-1]["actions"] and not tr.get("receipt_only")


@pytest.mark.parametrize("confidence,approved,sole,expected", [
    (.85, True, True, True), (.99, True, False, False), (.84, True, True, False), (.99, False, True, False),
])
def test_omitted_display_label_requires_prior_authority_and_a_fresh_whole_command_vote(
        confidence, approved, sole, expected):
    text = "現在一起打開第一本書吧。"
    with app() as (client, model):
        model.source_vote = dict(owner="unclear", question="other", presentation="unspecified")
        calls = track_inspection(model, text, sole_request=sole)
        tr, frames, _ = ask(client, model, text, action="inspect", target="book_01",
                            approved=approved, update=dict(confidence=confidence), verdict="unsupported")
        assert bool(calls) is (approved and confidence >= .85)
        assert bool(frames[-1]["actions"]) is expected
        assert bool(tr.get("receipt_only")) is expected


@pytest.mark.parametrize("failure", ["", "life_anchor", "life_premise"])
def test_approved_command_is_reviewed_again_only_if_the_aside_fails(monkeypatch, failure):
    text = "翻开第一本书吧。"
    with app() as (client, model):
        calls = track_inspection(model, text)

        async def check(*args):
            assert not calls
            return failure

        monkeypatch.setattr(life_history, "verify", check)
        tr, frames, _ = ask(client, model, text, action="inspect", target="book_01", spoken="来，一起看。")
        assert len(calls) == int(bool(failure))
        assert bool(tr.get("receipt_only")) == bool(failure)
        assert [a["target_id"] for a in frames[-1]["actions"]] == ["book_01"]
        assert frames[-1]["speech_before"] == ("" if failure else "来，一起看。")


@pytest.mark.parametrize("words,target,presentation,ok", [
    ("帮我指一下红茶。", "tea_black", "request_display", True),
    ("指給我看第一本書在哪邊。", "book_01", "show", True),
    ("红茶和第一本书，指给我看看。", "tea_black", "show", False),
    ("指一下红茶。", "book_01", "show", False),
    ("指一下那个。", "tea_black", "show", False),
    ("指一下红茶。", "tea_black", "unspecified", False),
])
def test_named_point_preserves_only_an_independently_authorized_command(
        monkeypatch, words, target, presentation, ok):
    async def reject_aside(*args):
        return "life_unsupported"

    monkeypatch.setattr(life_history, "verify", reject_aside)
    with app() as (client, model):
        model.source_vote = dict(owner="unclear", question="other", presentation=presentation)
        trace, frames, _ = ask(client, model, words, action="point_at", target=target, spoken="我以前拿過。")
        assert bool(trace.get("receipt_only")) is ok
        assert [a["target_id"] for a in frames[-1]["actions"]] == ([target] if ok else [])
        assert "我以前拿過" not in frames[-1]["speech_before"]
        assert not frames[-1]["memory_refs"]
        if ok:
            assert frames[-1]["speech_before"] == ""
