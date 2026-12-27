"""Evidence and scheduling constraints in live, chunked turns."""
import asyncio
import json

import pytest

from test_episodes import app, ask
from test_initiative_continuity import observe
from test_turn_proposal import plain
from yining_agent import adjudication, episodes, life_history
from yining_agent.turn_proposal import PASSIVE


def test_changed_event_cancels_obsolete_review_and_checks_new_performance():
    with app() as (client, model):
        model.secondary = {"event": "none"}
        old, new = "我不要再見到你了。", "原來你說的是小說。"
        checked = []
        complete = model._complete

        async def blocked(job):
            if adjudication.SPEECH in job["messages"][0]["content"]:
                view = json.loads(job["messages"][-1]["content"])
                line = view["以寧草稿"]["speech"]
                checked.append(line)
                if line == old:
                    await asyncio.sleep(2)
            return await complete(job)

        model._complete = blocked
        update = {**plain(old), "reliability": -7, "mind": ["受傷", "想離開", ""]}
        trace, frames, _ = ask(client, model, "我在講小說人物的往事。", event="breakup",
                               update=update, spoken=new)
        assert trace["obsolete_audit_cancelled"] and trace["consistency"] == "rebind"
        assert checked == [old, new]
        assert frames[-1]["speech_before"] == new


@pytest.mark.parametrize("field", ["canon", "background", "keepsake"])
def test_critic_can_find_projected_prop_source_without_granting_it(field):
    text = "我在封套里放了一张地图"
    view = {"character": {"life_keys": ["routine"], "life": {"routine": "下午去散步"}},
            "scene": {"objects": [{"id": "paper", field: "我在封套裡放了一張地圖。"}]},
            "以寧草稿": {"speech": text}}
    assert life_history.source_index(view) == {"paper": "我在封套裡放了一張地圖"}
    assert life_history.check(view, ["routine"]) == "life_anchor"
    assert life_history.check(view, ["paper"]) == ""
    # A matching title, conversation, or a previous, less restricted view
    # must not restore a hidden object's history.
    view["scene"]["objects"] = [{"id": "paper", "name": text}]
    view["dialogue"] = [text]
    assert life_history.source_index(view) == {}
    assert life_history.check(view, ["paper"]) == "life_source"


def test_source_index_is_bounded_and_does_not_approve_contradictions():
    source = "我去過山上的劇場"
    view = {"scene": {"objects": [{"id": str(i), "canon": source} for i in range(8)]},
            "以寧草稿": {"speech": "我沒去過山上的劇場"}}
    candidates = life_history.source_index(view)
    assert len(candidates) == 3
    key = next(iter(candidates))
    line = view["以寧草稿"]["speech"]
    review = life_history.ClaimReview(parts=[(line, "denial", key, source)], unsupported_premise=False)
    assert review.reason(dict(speech=line, sources={key: [source]}, shared_refs=False)) == "life_denial"


@pytest.mark.parametrize("tail,combined", [
    ({}, True), ({"plan": ["propose", "", "一起去散步", "放晴", 2]}, False),
])
def test_chunked_read_only_audit_never_covers_late_authority(tail, combined):
    with app() as (client, model):
        complete, calls = model._complete, []

        async def check(job):
            system = job["messages"][0]["content"]
            if PASSIVE in system:
                calls.append("combined")
                return json.dumps(dict(personal="none", life=[], roles="aligned",
                                       grounded="present", speech="ok", answers=[],
                                       passive=True, coherent=True))
            if system.startswith(episodes.BOUNDARY + adjudication.INPUT):
                calls.append("input")
            return await complete(job)

        async def stream(job):
            row = json.loads(await check(job))
            voice = row.pop("delivery")
            row.pop("plan")
            # The real source reader typically finishes while the first
            # streamed fields are being generated.
            for _ in range(12):
                await asyncio.sleep(0)
            yield json.dumps(row)[:-1] + ","
            yield json.dumps(dict(delivery=voice))[1:-1]
            await asyncio.sleep(0)
            yield ("," + json.dumps(tail)[1:]) if tail else "}"

        model.events, model._complete = stream, check
        result, frames, _ = ask(client, model, "雨聲好舒服。", update=plain("嗯，我也想多聽一會。"))
        assert not result["error"]
        assert calls.count("combined") == 1
        assert calls.count("input") == int(not combined)
        assert (result["audit_mode"] == "passive") is combined
        assert not frames[-1]["actions"]


@pytest.mark.parametrize("original,quote,boundary", [
    ("先別找我說話，我想寫完這一頁。", "先別找我說話", True),
    ("我想聽你說說看。", "先別找我說話", False),
])
def test_only_a_recent_grounded_request_can_limit_autonomous_speech(original, quote, boundary):
    with app() as (client, model):
        ask(client, model, original, spoken="我聽到了。", receipt=True)
        model.secondary = dict(invitation="space", invitation_quote=quote)
        trace, frames, _ = observe(client, model, move="offer", spoken="來看看這個？")
        assert ["玩家", original] in model.review_input["dialogue"]
        assert bool(frames[-1]["speech_before"]) is not boundary
        assert bool(trace.get("space_conflict")) is boundary
        assert not frames[-1]["actions"]


@pytest.mark.parametrize("line,ok", [
    ("我平常收集郵票。", True), ("我平常收集郵票", True),
    ("我收集郵票。", False), ("他平常收集郵票。", False),
    ("我平常收集郵票，我也收舊信。", False), ("我平常收集郵票？", False),
])
def test_public_sentence_proof_never_invents_a_span(line, ok):
    assert life_history.exact_statement(line, {"routine": ["我平常收集郵票。"]}) is ok
    assert not life_history.exact_statement(line, {"routine": ["她說我平常收集郵票。"]})
    assert not life_history.exact_statement(line, {"routine": ["我平常收集郵票。"], "bio": ["我喜歡花。"]})
