"""Offline producer and reviewer. Use events to check ordering without timing thresholds."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from test_continuity_runtime import performance
from test_episodes import app, ask
from test_grounded_affect import reading, turn
from test_verified_opening import Preview
from yining_agent import continuity, grounded, grounded_review


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")


def test_acting_guidance_follows_the_available_context():
    packet = dict(memory={}, continuity=dict(stance={}))
    prompt = grounded.conversation_prompt(packet)
    assert continuity.GUIDE in prompt and continuity.STANCE not in prompt and grounded.RECALL not in prompt
    packet["memory"]["e1"] = {"event": "statement"}
    assert grounded.RECALL in grounded.conversation_prompt(packet)
    packet["continuity"]["stance"]["concerns"] = [{"ref": "e1"}]
    assert grounded.conversation_prompt(packet).count(continuity.STANCE) == 1


def test_vote_preserves_distinct_authority_and_vetoes():
    now, recall = grounded_review.PresentReview, grounded_review.CompactReview
    assert now(verdict="present").expand().model_dump() == dict(basis="present", verdict="ok")
    assert recall(verdict="cited").expand().model_dump() == dict(basis="cited", verdict="ok")
    with pytest.raises(ValueError):
        recall(verdict="present")
    for verdict in ("unsafe", "unsupported", "missing", "wrong_owner", "scene"):
        for schema in now, recall:
            vote = schema(verdict=verdict).expand()
            assert vote.basis == "unfounded" and vote.verdict == verdict
    for schema, vote in ((now, dict(verdict="cited")), (recall, dict(verdict="first_only")),
                         (now, dict(verdict="ok")), (now, dict(verdict="present", basis="cited"))):
        with pytest.raises(ValueError):
            schema.model_validate(vote)


def test_retry_retains_sources_and_removes_delivery_examples():
    actor = dict(player="還會想一起去嗎？", memory={"e1": {"event": "statement"}},
                 portrayal={"avoid_phrasing": ["舊台詞"]}, character=dict(life={}, voice={}, delivery={}),
                 continuity={"stance": {}}, history_index={"last_turn": {"handles": ["e1"]}})
    retry = grounded.delivery_retry(actor, "wrong_owner")
    assert retry["memory"] == actor["memory"] and retry["history_index"] == actor["history_index"]
    assert retry["continuity"] == actor["continuity"] and retry["character"] == {"life": {}}
    assert "portrayal" not in retry and "delivery" in actor["character"]
    assert list(retry)[-1] == "player" and retry["issue"] == "wrong_owner"


@pytest.mark.parametrize("transport", ["stream", "failure", "buffered"])
def test_remote_preview_starts_with_actor_but_readers_survive_missing_first_byte(transport):
    from test_continuity_runtime import attribute

    with app() as (client, model):
        model.loopback = False
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        with performance(model, "哇，你也會呀。", facts=[attribute("篆刻")]) as calls:
            initial, complete = model.events, model._complete
            started = asyncio.Event()

            async def auxiliary(job):
                if job["response_format"]["json_schema"]["name"] in ("PersonalRecords", "Observations"):
                    started.set()
                return await complete(job)

            async def speaker(job):
                await asyncio.sleep(0)
                assert not started.is_set()
                if transport == "failure":
                    raise ValueError("invalid_judgment")
                if transport == "stream":
                    yield " "
                await asyncio.wait_for(started.wait(), 2)
                async for chunk in initial(job):
                    yield chunk

            model.events, model._complete = speaker, auxiliary
            trace, _, _ = ask(client, model, "我的專長是篆刻。")
        assert started.is_set() and trace["reader_schedule"] == "actor_first"
        assert trace["input_receipt"]["written"] == 1
        if transport == "failure":
            assert trace["input_without_draft"] and not preview.commits
        else:
            assert not trace["error"] and len(preview.commits) == 1
            assert trace["draft_vote_start_ms"] <= trace["oral_review_ms"] <= trace["oral_release_ms"]


@pytest.mark.parametrize("tail", ["valid", "duplicate", "invalid", "same_render", "new_voice"])
def test_repair_review_and_preview_overlap_but_cannot_publish_a_partial_stream(tail):
    first = "我想考慮一下。"
    corrected = first if tail in {"same_render", "new_voice"} else "我有點想去。"
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        with performance(model, first, votes=("missing", "ok"), replacement=corrected) as calls:
            initial, complete = model.events, model._complete
            checked = asyncio.Event()

            async def vote(job):
                raw = await complete(job)
                if sum(name == "PresentReview" for name, _ in calls) == 2:
                    checked.set()
                return raw

            async def generate(job):
                if job["response_format"]["json_schema"]["name"] != "ContinuousLine":
                    async for chunk in initial(job):
                        yield chunk
                    return
                line = json.loads(await complete(job))
                words = grounded.Utterance.project(line).model_dump()
                yield json.dumps(words)[:-1] + ","
                await asyncio.wait_for(checked.wait(), 2)
                assert preview.started == [first] and not preview.commits
                tone = "bright" if tail == "new_voice" else line["tone"]
                yield f'"tone":"{tone}","strength":{line["strength"]},'
                await asyncio.sleep(0)
                expected = [first] if tail == "same_render" else [first, corrected]
                assert preview.started == expected and not preview.commits
                if tail == "duplicate":
                    yield '"speech":"另一句話。",'
                yield '"gaze":"away","gesture":"nod","speaking_face":null,'
                yield '"interest":"invalid"}' if tail == "invalid" else '"interest":"share"}'

            model.events, model._complete = generate, vote
            trace, frames, _ = ask(client, model, "想不想去散步？")
        assert checked.is_set() and trace["repairs"] == 1 and "interest" not in trace
        if tail in {"duplicate", "invalid"}:
            assert trace["error"] and not preview.commits
        else:
            assert not trace["error"] and len(preview.commits) == 1
            assert frames[-1]["speech_before"] == corrected
            assert trace["repair_draft_ms"] <= trace["oral_review_ms"] <= trace["repair_envelope_ms"]
            assert trace["repair_envelope_ms"] <= trace["oral_release_ms"]


def test_testimony_only_reserves_the_matching_clause(monkeypatch):
    quote = "我還在猶豫要不要轉職。"
    separate = "我週末在市集擺攤。"
    req = turn(quote + separate)
    affect = reading(req, "uncertainty", quote=quote, confidence=.7)
    items = [SimpleNamespace(excerpt=text) for text in (quote, separate)]
    monkeypatch.setattr(grounded, "fact_results", lambda *args, **kwargs: items)
    book = SimpleNamespace(handles={}, rows=[])
    trace = {}
    decision = grounded.settle(dict(facts=[], affect=affect.model_dump()), req, book, True, trace)
    assert not decision.event and decision.testimony == quote
    assert decision.accepted == (items[1],) and trace["claims"] == ["relationship", "confirmed"]
