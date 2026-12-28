"""Properties of the speech-only review. No model service is contacted."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from test_episodes import app, ask, memories
from test_turn_proposal import plain
from test_verified_opening import assert_published, split
from yining_agent import episodes, source_scope, speech_scope, timing


def test_opening_only_needs_actor_and_one_independent_check_before_state_tail():
    with app() as (client, model):
        original = model._complete
        calls = []

        async def measured(job):
            system = job["messages"][0]["content"]
            calls.append(system)
            if speech_scope.SCOPE in system:
                data = json.loads(job["messages"][-1]["content"])
                assert set(data["以寧草稿"]) == {"move", "speech"}
                assert not {"appraisal", "owner", "select", "new_facts", "action"} & data.keys()
                assert not data["character"]["life"]
                assert all(not {"background", "canon", "keepsake"} & item.keys()
                           for item in data["scene"]["objects"])
            with timing.attempt():
                return await original(job)

        model._complete = measured
        preview = split(client, model, wait_for_commit=True)
        words = "要不要靠著我歇一會兒？"
        trace, frames, _ = ask(client, model, "今天事情好多，终于能休息了。", spoken=words, update=plain(words))
        assert_published(trace, frames, model, preview, words)
        assert not any(source_scope.PROMPT in prompt for prompt in calls)
        assert calls[0].startswith(episodes.READ) and speech_scope.SCOPE in calls[1]
        assert trace["scope_review"] == "shared" and trace["calls_at_release"] == 2
        assert trace["confirmed_input"] and len(calls) > 2


def _vote():
    return dict(owner="player", owner_words="我", disclosures=[],
                questions=[["memory", "u0"], ["memory", "u1"]],
                independent=True, roles="aligned", grounded="memory", personal="none",
                speech="ok", answers=["e2"], life=[], answer_spans=["a0", "a1"])


def _view():
    return {"玩家原話": "我参加的是哪场比赛？我拿了第几名？",
            "以寧草稿": dict(speech="你去的是接力賽，拿了第三名。", refs=["e2"], move="speak"),
            "evidence": {"e2": {"status": "active"}}, "scene": {}, "character": {}}


@pytest.mark.parametrize("patch", [
    dict(request="recommend"), dict(execution="open@drawer"),
    dict(personal="invented"), dict(owner="unclear", questions=[], disclosures=[]),
    dict(scene_id="drawer"), dict(defer=True),
])
def test_evidence_for_speech_cannot_authorize_actions_history_or_drop_a_question(patch):
    assert speech_scope.decode(json.dumps({**_vote(), **patch}), _view()) is None


def test_coverage_is_bound_to_the_spoken_words():
    scope, good = speech_scope.decode(json.dumps(_vote()), _view())
    assert len(scope.questions) == 2 and good.speech == "ok"
    _, incomplete = speech_scope.decode(json.dumps(dict(_vote(), answer_spans=["a1", "a1"])), _view())
    assert incomplete.speech == "missing"
    _, slow = speech_scope.decode(json.dumps(dict(_vote(), independent=False)), _view())
    assert not slow.independent and slow.speech == "ok"


def test_present_acknowledgement_has_no_write_or_owner_authority():
    view = {"玩家原話": "我有一把蓝伞，我同桌有一把黄伞。", "evidence": {},
            "以寧草稿": dict(speech="兩把顏色放在一起好亮。", refs=[], move="speak")}
    raw = dict(_vote(), answers=[], answer_spans=[], questions=[], grounded="present",
               owner="mixed", owner_words="", period="unusable", disclosures=[["u0", "u1"]])
    scope, vote = speech_scope.decode(json.dumps(raw), view)
    assert vote.speech == "ok" and not vote.period
    assert scope.presentation == "voice" and scope.owner == "unclear" and not scope.disclosures
    opening = SimpleNamespace(header=object(), closed=False)
    first = speech_scope.FirstReview(opening)
    first.offer(view)
    first.vote = vote
    assert first.needs_blind(SimpleNamespace(facts=[]), scope)
    assert speech_scope.decode(json.dumps(raw), dict(view, 玩家原話="这是谁的伞？")) is None


def test_missing_header_releases_waiter_without_any_network_request():
    async def run():
        first = speech_scope.FirstReview(None)
        observer = asyncio.create_task(first.observe(None, {}, lambda: asyncio.sleep(0, result="blind")))
        first.finish()
        assert await asyncio.wait_for(observer, 1) == "blind"

    asyncio.run(run())


def test_matching_words_do_not_carry_permission_to_retry_header():
    opening = SimpleNamespace(header=object(), closed=False)
    first = speech_scope.FirstReview(opening)
    first.offer(_view())
    first.vote = object()
    assert first.reuse(_view()) is first.vote
    opening.header = object()
    assert first.reuse(_view()) is None


def test_unavailable_speech_checker_does_not_cancel_an_independent_direct_add():
    with app() as (client, model):
        original = model._complete
        checked = asyncio.Event()

        async def congested(job):
            system = job["messages"][0]["content"]
            if speech_scope.SCOPE in system:
                await asyncio.wait_for(checked.wait(), 2)
                response = httpx.Response(429, request=httpx.Request("POST", "http://127.0.0.1"))
                response.raise_for_status()
            raw = await original(job)
            if not system.startswith(episodes.READ):
                checked.set()
            return raw

        model._complete = congested
        preview = split(client, model, wait_for_commit=False, override={"confidence": .93})
        text = "我給我的相機取名叫白鷺。"
        trace, _, _ = ask(client, model, text, spoken="聽起來好可愛。", update=plain("聽起來好可愛。"),
                          facts=[("我", "相機名字", "白鷺", "add", "")])
        assert trace["error"] == "http_429"
        assert sum("白鷺" in item["value"] for item in memories(client)) == 1
        assert not preview.approval.is_set()
