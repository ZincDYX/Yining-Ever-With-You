"""Real API surface, deterministic evaluator/transport failures."""
import asyncio
import json

import httpx
import pytest

from test_episodes import app, ask, memories, state
from yining_agent import adjudication, episode_flow, episodes
from yining_agent.providers import ChatProvider, GenerationLimit, streamed_text


def test_stalled_reading_drops_partial_audit_and_retries_without_resubmission():
    with app() as (client, model):
        original = model.events
        attempts = 0

        async def generate(job):
            nonlocal attempts
            if job["messages"][0]["content"].startswith(episodes.READ):
                attempts += 1
                if attempts == 1:
                    yield '{"event":"betrayal",'
                    raise httpx.ReadTimeout("stalled")
            async for s in original(job):
                yield s

        model.events = generate
        trace, frames, _ = ask(client, model, "我喜歡喝紅茶。", source="asr",
                               facts=[("我", "飲品", "紅茶", "add", "", "drink")])
        assert attempts == 2 and trace["interpretation_timeout_retry"]
        assert not trace["error"] and not trace["story_event"]
        assert frames[-1]["speech_before"] and sum(m["value"] == "紅茶" for m in memories(client)) == 1


def test_stalled_interpretation_cannot_extend_the_original_deadline():
    model = ChatProvider("http://127.0.0.1/v1", "fixture", output="live")
    model.budget = .25
    calls = []

    async def slow(job):
        calls.append("started")
        try:
            await asyncio.sleep(10)
        finally:
            calls.append("cancelled")

    model._complete = slow
    trace = {}

    async def run():
        task = asyncio.create_task(episode_flow.request(model, "read", {}, 100, retry_trace=trace,
                                                        stage="interpretation"))
        done, _ = await asyncio.wait({task}, timeout=.5)
        assert task in done, "the logical deadline must cover all attempts"
        with pytest.raises(asyncio.TimeoutError):
            await task

    asyncio.run(run())
    # No transport error was raised. The non-streaming call has no
    # heartbeat, so a slow request is cancelled only at the hard deadline.
    assert calls == ["started", "cancelled"]
    assert not trace.get("interpretation_timeout_retry")


def test_confirmed_failure_is_not_a_second_invitation_to_submit():
    with app() as (client, model):
        assert client.get("/v1/capabilities").json()["sensed_turn_budget_seconds"] == 18
        tr, frames, req = ask(client, model, "我喜歡烏龍茶。", verdict="owner",
                              facts=[("我", "飲料", "烏龍茶", "add", "", "drink")])
        assert tr["phase"] == "input_only" and frames[-1]["confirmed_input"]
        assert not frames[-1]["actions"]
        assert client.post("/v1/turns", json=req).json()["confirmed_input"]
        assert [m["value"] for m in memories(client)].count("烏龍茶") == 1
        model.episodes = False
        assert client.get("/v1/capabilities").json()["sensed_turn_budget_seconds"] == model.budget


@pytest.mark.parametrize("override,ok", [
    ({}, True), ({"quote": "我也想。"}, False), ({"casual": False}, False),
    ({"no_commitment": False}, False), ({"present_only": "true"}, False),
])
def test_analysis_failure_needs_separate_grounding_without_writes(override, ok):
    with app() as (client, model):
        previous = state(client)
        reply = "嗯，有點睏了。"
        original = model._complete

        async def evaluate(job):
            if job["messages"][0]["content"].startswith(episodes.BOUNDARY + adjudication.PRESENT_ONLY):
                return json.dumps({**dict(quote=reply, casual=True, present_only=True, no_commitment=True),
                                   **override})
            return await original(job)

        model._complete = evaluate
        tr, frames, _ = ask(client, model, "在打哈欠喔？", who="invalid", spoken=reply, source="asr")
        assert bool(tr.get("response_only")) == ok
        assert (frames[-1]["speech_before"] == reply) == ok
        assert not frames[-1]["actions"] and not frames[-1]["confirmed_input"]
        assert not memories(client)
        assert state(client)["relationship"] == previous["relationship"]


@pytest.mark.parametrize("approved", [False, True])
def test_mixed_query_cannot_overrule_an_explicit_gesture_denial(approved):
    with app() as (client, model):
        model.source_vote = dict(owner="player", owner_words="我", presentation="show")
        ask(client, model, "我最愛紅茶。", facts=[("我", "飲料", "紅茶", "add", "", "drink")])
        model.secondary = {"action": approved}
        tr, frames, _ = ask(client, model, "我最喜歡喝什麼？幫我選一下好不好？",
                            action="recommend", who="question", grounded="memory",
                            spoken="紅茶呀。", recall=True, refs=["e0"])
        assert not tr["error"]
        assert bool(frames[-1]["actions"]) == approved


@pytest.mark.parametrize("action,target,permission,allow", [
    ("look_at", "", "choose", True),
    ("point_at", "tea_black", "choose", True),
    ("point_at", "water", "choose", False),
    ("point_at", "tea_black", "unknown", False),
    ("look_at", "", "decline", False),
    ("recommend", "", "choose", False),
    ("none", "", "decline", False),
])
def test_unbound_selection_has_its_own_permission(action, target, permission, allow):
    text = "照我的口味，能指出一杯嗎？"
    with app() as (client, model):
        model.source_vote = dict(owner="player", owner_words="我", presentation="show")
        ask(client, model, "我喜歡紅茶。", facts=[("我", "飲品", "紅茶", "add", "", "drink")])
        model.secondary = {"action": False, "preference_request": permission}
        original = model._complete

        async def audit(job):
            system = job["messages"][0]["content"]
            if system.startswith(episodes.BOUNDARY + adjudication.GESTURE):
                return json.dumps(dict(intent="choose", quote=text, immediate=True))
            data = json.loads(await original(job))
            if system.startswith(episodes.BOUNDARY + adjudication.SPEECH):
                data["request"] = "recommend"
            return json.dumps(data)

        model._complete = audit
        tr, frames, _ = ask(client, model, text, who="question", action=action, target=target,
                            grounded="memory", spoken="你喜歡紅茶。", recall=True, refs=["e0"])
        assert not tr["error"] and not tr["action_authorized"]
        assert [(a["type"], a["target_id"]) for a in frames[-1]["actions"]] == (
            [("point_at", "tea_black")] if allow else [])


def test_quote_cannot_drop_a_negation():
    vote = adjudication.GestureRequest(intent="choose", quote="幫我選一本", immediate=True)
    assert not vote.confirms("不用幫我選一本，我先看看。")


def test_direct_defaults_do_not_leak_to_compatible_hosts():
    direct = ChatProvider("https://api.deepseek.com", "fixture", output="live")
    other = ChatProvider("https://example.org/v1", "fixture", output="live")
    assert direct.effort == "disabled" and direct.limit_field == "max_tokens"
    assert other.effort == "" and other.limit_field == "max_completion_tokens"


def test_full_response_after_requesting_sse_is_validated():
    async def decode(reason, **extra):
        message = {"content": "valid", **extra}
        response = httpx.Response(200, json={"choices": [{"message": message, "finish_reason": reason}]})
        return [part async for part in streamed_text(response)]

    assert asyncio.run(decode("stop")) == ["valid"]
    with pytest.raises(GenerationLimit):
        asyncio.run(decode("length"))
    with pytest.raises(ValueError):
        asyncio.run(decode("stop", refusal="unavailable"))


@pytest.mark.parametrize("kind,attempts", [("length", 2), ("disconnect", 2), (503, 2), (401, 1), (429, 1)])
def test_retry_only_the_failed_generation_with_a_bounded_budget(kind, attempts):
    model = ChatProvider("http://127.0.0.1/v1", "fixture", output="live")
    caps = []

    async def send(job):
        caps.append(job[model.limit_field])
        if len(caps) > 1:
            return "{}"
        if kind == "length":
            raise GenerationLimit()
        if kind == "disconnect":
            raise httpx.ReadError("closed")
        httpx.Response(kind, request=httpx.Request("POST", model.url)).raise_for_status()

    model._complete = send
    request = episode_flow.request(model, "json", {}, 120)
    if attempts == 1:
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(request)
    else:
        assert asyncio.run(request) == "{}"
    assert len(caps) == attempts
    assert (caps[-1] > caps[0]) == (kind == "length")


@pytest.mark.parametrize("status", ["succeeded", "failed"])
def test_next_turn_receives_one_verified_outcome_even_on_duplicate_receipt(status):
    from test_api import feedback

    with app() as (client, model):
        _, frames, req = ask(client, model, "一起看這本吧。", action="inspect", target="book_01",
                             spoken="嗯，好啊。", receipt=True)
        result = feedback(frames[-1], status=status)
        result.update(profile_id=req["profile_id"], session_id=req["session_id"])
        for _ in range(2):
            assert client.post("/v1/actions/results", json=result).json()["status"] == status
        ask(client, model, "我們接著做什麼呢？", who="question")
        outcomes = [dict(action="inspect", target="book_01", status=status)]
        if status == "succeeded":
            outcomes[0].update(actor="yining", shared=True)
        assert model.packet["recent"][-1]["outcomes"] == outcomes
        assert model.review_input["prior_outcomes"] == outcomes
        assert ["場景回執", outcomes] in model.actor_input["dialogue"]
        assert any(m["kind"] == "episode" for m in memories(client)) == (status == "succeeded")


@pytest.mark.parametrize("override,accept", [
    ({}, True), (dict(source=""), False), (dict(source="我沒有來。"), False),
    (dict(quote="你忘了。"), False), (dict(actor_is_player=False), False),
    (dict(supported=False), False), (dict(event_ref="e9"), False), (dict(asks_report=False), False),
])
def test_review_of_reported_event_requires_exact_evidence_and_actor(override, accept):
    from types import SimpleNamespace

    line = SimpleNamespace(refs=["e1"], speech="你說你故意失約。")
    pending = {"e1": {"source": "我故意失約了。"}}
    fields = dict(asks_report=True, supported=True, actor_is_player=True, quote=line.speech,
                  source=pending["e1"]["source"], event_ref="e1")
    vote = adjudication.ReportReview.model_validate({**fields, **override})
    assert vote.confirms(line, pending) == accept
    assert not vote.confirms(line, {"e1": {"event": "breach"}})


def test_disputed_history_redraft_cannot_use_an_event_label_alone():
    with app() as (client, model):
        source = "我故意沒有赴約。"
        answer = "你說你故意沒有赴約。"
        ask(client, model, source, event="breach", spoken="我等很久了。")
        original = model._complete
        model.stance = dict(stance="other", answerable=True, quote="我有點難過。")

        async def check(job):
            system, packet = [m["content"] for m in job["messages"]]
            if system.startswith(episodes.BOUNDARY + adjudication.FEELING_DRAFT):
                ref, = json.loads(packet)["pending"]
                return json.dumps(dict(kind="reported_event", event_ref=ref, speech=answer))
            if system.startswith(episodes.BOUNDARY + adjudication.REPORT_REVIEW):
                ref, = json.loads(packet)["pending"]
                return json.dumps(dict(asks_report=True, supported=True, actor_is_player=True,
                                       quote=answer, event_ref=ref, source=source))
            return await original(job)

        model._complete = check
        trace, frames, _ = ask(client, model, "之前我說了什麼？", who="question", recall=True,
                               grounded="present", spoken="我有點難過。", verdict="missing")
        assert trace["report_verified"] and not trace["error"]
        assert frames[-1]["speech_before"] == answer
        assert frames[-1]["memory_refs"] and not frames[-1]["actions"]


@pytest.mark.parametrize("extra,allowed", [
    ({}, True),
    (dict(quote="同時在交往"), False),
    (dict(recipient="other"), False),
    (dict(event="none"), False),
    (dict(parent="e3"), False),
])
def test_event_only_corroboration_does_not_grant_action_authority(extra, allowed):
    with app() as (client, model):
        text = "我一直瞞著你，跟另一個人同時在交往"
        model.arbitration = dict(event="betrayal", quote=text, agent="player", recipient="yining")
        model.arbitration.update(extra)
        trace, frames, _ = ask(client, model, text, event="betrayal", source="asr",
                               update={"confidence": .81}, action="inspect", target="book_01")
        assert trace["event_corroborated"] == allowed
        assert (trace["story_event"] == "betrayal") == allowed
        assert not frames[-1]["actions"]
        assert sum(m["value"] == "betrayal" for m in memories(client)) == int(allowed)


@pytest.mark.parametrize("status", ["succeeded", "failed"])
def test_explicit_command_can_wait_silently_for_the_real_outcome(status):
    from test_api import feedback

    with app() as (client, model):
        rejected = "我已經看完了。"
        trace, frames, req = ask(client, model, "請幫我看第一本書。", action="inspect",
                                 target="book_01", spoken=rejected, verdict="premature")
        plan = frames[-1]
        assert trace["receipt_only"] and not trace["error"]
        assert plan["speech_before"] == "" and len(plan["actions"]) == 1
        assert not any(m["kind"] == "episode" for m in memories(client))
        receipt = feedback(plan, status=status)
        receipt.update(profile_id=req["profile_id"], session_id=req["session_id"])
        final = client.post("/v1/actions/results", json=receipt).json()
        assert final["status"] == status and final["speech_after"] != rejected
        assert any(m["kind"] == "episode" for m in memories(client)) == (status == "succeeded")


@pytest.mark.parametrize("approved,who", [(False, "self"), (True, "other"), (True, "hypothetical")])
def test_silence_does_not_authorize_an_ambiguous_action(approved, who):
    with app() as (client, model):
        trace, frames, _ = ask(client, model, "假設我要你看看第一本書。", action="inspect",
                               target="book_01", spoken="我看過了。", verdict="premature",
                               approved=approved, who=who)
        assert not trace.get("receipt_only") and not frames[-1]["actions"]


@pytest.mark.parametrize("disclosure", [False, True])
def test_current_disclosure_or_her_own_taste_is_not_a_recall_task(disclosure):
    with app() as (client, model):
        model.secondary = {"preference_request": "unknown" if disclosure else "character"}
        model.request = "none"
        facts = [("我", "飲料", "紅茶", "add", "", "drink")] if disclosure else []
        trace, frames, _ = ask(client, model,
                               "我最喜歡喝紅茶。" if disclosure else "你想介紹哪一本漫畫？",
                               action="recommend", facts=facts, who="self" if disclosure else "question",
                               spoken="我也喜歡。" if disclosure else "我想先給你看自己的畫稿。")
        assert not trace["error"] and not frames[-1]["actions"]
        assert trace["constraint"] == "present_exchange"


def test_switch_intent_matches_current_state_and_reviewer():
    with app() as (client, model):
        ask(client, model, "看看這裡。")
        lamp = next(o for o in model.packet["objects"] if o["id"] == "lamp_01")
        assert "toggle" in lamp["actions"]
        assert lamp["power_intent"] == ("lamp_off" if lamp["active"] else "lamp_on")
        assert lamp in model.review_input["objects"]


def test_receipt_only_proves_the_observed_object_and_requires_both_people():
    event = {"action": "inspect", "target": "book_01", "shared": True}
    assert adjudication.explicit_answer(event, "第一本書。")
    assert not adjudication.explicit_answer(event, "第二本書。")
    assert not adjudication.explicit_answer(dict(event, shared=False), "第一本書。")


@pytest.mark.parametrize("stage,instruction", [
    ("input_review", episodes.BOUNDARY + adjudication.INPUT),
    ("speech_review", episodes.BOUNDARY + adjudication.SPEECH),
])
def test_stalled_critic_retries_only_that_review(stage, instruction):
    with app() as (client, model):
        attempts = []
        complete = model._complete

        async def stalled(job):
            if job["messages"][0]["content"].startswith(instruction):
                attempts.append(job["messages"][-1]["content"])
                if len(attempts) == 1:
                    raise httpx.ReadTimeout("synthetic review outage")
            return await complete(job)

        model._complete = stalled
        trace, frames, _ = ask(client, model, "平日我大多喝紅茶。",
                               facts=[("我", "飲品", "紅茶", "add", "", "drink")])
        assert not trace["error"] and trace[stage + "_timeout_retry"]
        assert len(attempts) == 2 and attempts[0] == attempts[1]
        assert model.requests == 1 and not frames[-1]["actions"]
        assert sum(m["value"] == "紅茶" for m in memories(client)) == 1


def test_a_stalled_actor_discards_its_own_partial_draft():
    with app() as (client, model):
        events = model.events
        calls = 0

        async def stalled(job):
            nonlocal calls
            if job["messages"][0]["content"].startswith(episodes.SPEAK):
                calls += 1
                if calls == 1:
                    yield '{"speech":"partial",'
                    raise httpx.ReadTimeout("synthetic actor outage")
            async for piece in events(job):
                yield piece

        model.events = stalled
        trace, frames, _ = ask(client, model, "今天過得怎麼樣？", spoken="今天挺好的。")
        assert calls == 2 and trace["response_timeout_retry"]
        assert not trace["error"] and frames[-1]["speech_before"] == "今天挺好的。"


def test_timeout_then_stale_connection_restarts_only_interpretation():
    with app() as (client, model):
        events = model.events
        attempts = 0

        async def generate(job):
            nonlocal attempts
            if job["messages"][0]["content"].startswith(episodes.READ):
                attempts += 1
                if attempts < 3:
                    yield '{"event":"betrayal",'
                    if attempts == 1:
                        raise httpx.ReadTimeout("stalled")
                    raise BrokenPipeError()
            async for piece in events(job):
                yield piece

        model.events = generate
        trace, frames, _ = ask(client, model, "我的筆袋叫小舟。", facts=[("我", "筆袋名字", "小舟", "add", "")])
        assert attempts == 3 and trace["interpretation_reconnect"]
        assert not trace["error"] and not trace["story_event"]
        assert trace["fact_results"] == ["ADD"] and not frames[-1]["actions"]
