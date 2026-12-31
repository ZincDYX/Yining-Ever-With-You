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


def test_retry_retains_spoken_style_and_sources_without_stage_directions():
    actor = dict(player="還會想一起去嗎？", memory={"e1": {"event": "statement"}},
                 portrayal={"avoid_phrasing": ["舊台詞"]}, character=dict(life={}, voice="私下愛捉弄人", delivery="轉頭"),
                 continuity={"stance": {}}, history_index={"last_turn": {"handles": ["e1"]}})
    retry = grounded.delivery_retry(actor, "wrong_owner")
    assert retry["memory"] == actor["memory"] and retry["history_index"] == actor["history_index"]
    assert retry["continuity"] == actor["continuity"] and retry["character"] == {"life": {}, "voice": "私下愛捉弄人"}
    assert "portrayal" not in retry and "delivery" in actor["character"]
    assert list(retry)[-1] == "player" and retry["issue"] == "wrong_owner"


def test_rhythm_only_looks_at_uninterrupted_adjacent_exchanges():
    a = dict(player="出門散步了", yining="出門散步喔？")
    b = dict(player="路過甜品店", yining="甜品店？")
    assert len(continuity.conversation_rhythm([a, b])) == 2
    assert not continuity.conversation_rhythm([a])
    for gap in (dict(a, cut=True), dict(b, pending=True), dict(a, player=""), dict(b, yining="")):
        assert not continuity.conversation_rhythm([a, gap, b])
    assert not continuity.conversation_rhythm([a, b, dict(b, yining="我餓了。")])


def test_only_unspoken_authorised_fields_guide_a_local_repair():
    actor = dict(player="想知道", character={"voice": "玩笑"}, memory={
        "e1": dict(attribute="專長", value="木工"),
        "e2": dict(attribute="專長", value="剪紙"),
        "e3": dict(attribute="興趣", value="桌遊"),
        "e4": dict(attribute="經歷", value="渡江", experience=True)})
    line = SimpleNamespace(speech="剪纸和手藝。", refs=["e1", "e2", "e4", "e5"])
    retry = grounded.delivery_retry(actor, "missing", local_draft=line)
    assert retry["cited_words"] == {"e1": "木工"}
    assert line.speech not in str(retry) and "cited_words" not in actor
    assert "cited_words" not in grounded.delivery_retry(actor, "missing")
    assert "cited_words" not in grounded.delivery_retry(actor, "wrong_owner", local_draft=line)


def test_rhythm_does_not_reach_the_judge_or_create_evidence():
    with app() as (client, model):
        for question, reply in [("我想去釣魚", "你想去釣魚？"), ("也想去划船", "也想去划船？")]:
            with performance(model, reply):
                assert not ask(client, model, question, receipt=True)[0]["error"]
        with performance(model, "那我選後面那個。") as calls:
            assert not ask(client, model, "你呢？")[0]["error"]
        payloads = dict(calls)
        speaker = payloads["ContinuousTurn"]
        assert list(speaker)[-2:] == ["recent", "player"]
        assert len(speaker["rhythm"]) == 2
        assert all("rhythm" not in v for name, v in calls if name != "ContinuousTurn")
        assert not payloads["PresentReview"]["evidence"]
        assert "voice" not in payloads["PresentReview"]["character"]


@pytest.mark.parametrize("script", [
    "「怎麼了？」她低下頭，「不想去嗎？」",
    "“好呀！”我轉身。“出發吧。”",
])
def test_spliced_narration_never_enters_synthesis_or_history(script):
    with app() as (client, model):
        preview = client.app.state.core.preview = Preview()
        with performance(model, script, replacement="走吧。") as calls:
            trace, frames, _ = ask(client, model, "要出發嗎？", receipt=True)
        assert trace["draft_rejection_stage"] == "local"
        assert trace["speech_issue"] == "untrusted_speech"
        assert frames[-1]["speech_before"] == "走吧。"
        assert script not in str(calls) and script not in str(preview.commits)


@pytest.mark.parametrize("kind,refs,votes,issue", [
    ("scene", [], ("ok",), None),
    ("scene", [], ("unsupported", "ok"), "unsupported"),
    ("scene", ["e5"], ("ok",), "unsupported"),
    ("now", ["e5"], ("ok",), "unsupported"),
    ("uncertain", ["e5"], ("ok",), "unsupported"),
    ("memory", [], ("ok",), "unsupported"),
    ("history", [], ("ok",), "unsupported"),
])
def test_tag_recovery_still_requires_valid_handles_and_oral_review(monkeypatch, kind, refs, votes, issue):
    async def dialogue(judge, actor, trace):
        trace["scene_requested"] = False
        return "dialogue"

    monkeypatch.setattr(grounded_review, "confirm_scene", dialogue)
    with app() as (client, model):
        first, second = "我想去。", "還在考慮啦。"
        preview = client.app.state.core.preview = Preview()
        with performance(model, first, votes=votes, replacement=second) as calls:
            initial = model.events

            async def mistag(job):
                if job["response_format"]["json_schema"]["name"] == "ContinuousTurn":
                    raw = json.loads("".join([x async for x in initial(job)]))
                    raw["line"].update(kind=kind, refs=refs)
                    yield json.dumps(raw, ensure_ascii=False)
                else:
                    async for x in initial(job):
                        yield x

            model.events = mistag
            trace, frames, _ = ask(client, model, "要去嗎？", receipt=True)
        assert not trace["error"] and trace.get("speech_issue") == issue
        assert ("scene_requested" in trace) == (kind == "scene")
        assert trace.get("draft_route") == ("memory" if refs else "now" if kind == "scene" else None)
        assert sum(name == "PresentReview" for name, _ in calls) == len(votes)
        assert frames[-1]["speech_before"] == (second if issue else first)
        assert len(preview.commits) == 1 and (not issue or first not in str(preview.commits))


def test_short_quotes_inside_speech_are_still_spoken():
    with app() as (client, model):
        line = "你說的「還好」到底是多好？"
        with performance(model, line):
            trace, frames, _ = ask(client, model, "還好。")
        assert not trace["error"] and frames[-1]["speech_before"] == line


def test_only_the_first_spoken_take_gets_more_sampling_variation():
    with app() as (client, model):
        model.model = "deepseek-ai/DeepSeek-Flash"
        model.effort = ""
        seen = []
        with performance(model, "你呢？", votes=("missing", "ok"), replacement="好啊。"):
            original = model.events
            complete = model._complete

            def note(job):
                seen.append((job["response_format"]["json_schema"]["name"], job["temperature"]))

            async def stream(job):
                note(job)
                async for part in original(job):
                    yield part

            async def buffered(job):
                note(job)
                return await complete(job)

            model.events, model._complete = stream, buffered
            trace, _, _ = ask(client, model, "要去嗎？")
        assert not trace["error"]
        assert ("ContinuousTurn", .55) in seen and ("ContinuousLine", .4) in seen
        assert ("PresentReview", 0) in seen
        assert all(temp == 0 for schema, temp in seen if not schema.startswith("Continuous"))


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
