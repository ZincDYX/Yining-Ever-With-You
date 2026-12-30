"""Only the performer may see motives. Delivery is never a source of evidence."""
import pytest

from test_episodes import app, ask
from test_grounded import script, turn
from test_verified_opening import Preview
from yining_agent import acting, episodes, grounded, life_history, portrayal
from yining_agent.preview import SpeechPreview


@pytest.fixture(autouse=True)
def enable_grounded(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "grounded")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")


def test_private_motives_are_not_another_record_or_a_script():
    card = acting.card()
    private = portrayal.acting_context(dict(character=card))
    assert private["private"]["vulnerability"] == card["vulnerability"]
    assert private["private"]["aspiration"] == card["aspiration"]
    assert card["author"]["lines"] not in str(private)
    assert portrayal.DIRECTION in grounded.SPEAK and portrayal.DIRECTION in episodes.PERFORMANCE
    assert "vulnerability" not in life_history.character(card, critic=True)
    assert not {"author", "lines", "vulnerability", "aspiration"} & set(life_history.character(card)["life"])


def test_only_bounded_presentation_context_is_forwarded():
    card = {"vulnerability": "private", "author": {"lines": "example"}}
    cues = portrayal.acting_context(dict(
        character=card, delivery=["still", "soft", "gentle", "fond"],
        continuity={"affinity": .53, "persistence": .6, "intentions": {"belief": "unconfirmed"}},
        avoid_phrasing=list("abcd")))
    assert cues == dict(private={"vulnerability": "private"}, carry={"affinity": .53, "persistence": .6},
                        recent_delivery=["soft", "gentle", "fond"], avoid_phrasing=["a", "b", "c"])


def test_approved_face_can_change_after_listening_without_second_review_or_render():
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        candidate = turn("要不要一起？")
        candidate["line"].update(face="surprised", speaking_face="happy", tone="bright")
        calls = script(model, [candidate], ["ok"])
        trace, frames, _ = ask(client, model, "週末去走走？", receipt=True)
        assert not trace["error"]
        assert frames[0]["type"] == "reaction" and frames[0]["expression"]["preset"] == "surprised"
        assert frames[-1]["expression"]["preset"] == "happy"
        assert frames[-1]["speech_style"]["tone"] == "bright"
        assert len(preview.started) == len(preview.commits) == 1
        assert preview.approved
        assert len(calls) == 4
        assert [kind for kind, view in calls if "portrayal" in view] == ["Turn"]
        assert not any("vulnerability" in str(view) for name, view in calls if name != "Turn")
        calls = script(model, [turn("好啊。")], ["ok"])
        ask(client, model, "那早點出門吧。")
        assert dict(calls)["Turn"]["portrayal"]["recent_delivery"][-1] == "bright"


@pytest.mark.parametrize("next_face", ["angry", "neutral", "happy", "sad", "surprised", "relaxed", None])
def test_visual_transition_never_changes_prepared_audio(next_face):
    payload = turn("聽見了。")["line"]
    spoken = grounded.SpokenDraft.project(payload)
    confirmed = grounded.Line(**payload, speaking_face=next_face)
    assert confirmed.direction()["preset"] == (next_face or payload["face"])
    body = SpeechPreview._body(spoken.speech, spoken.direction())
    assert body == SpeechPreview._body(confirmed.speech, confirmed.direction())


def test_bad_late_expression_cannot_release_audio():
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        candidate = turn("晚安。")
        candidate["line"]["speaking_face"] = "not_a_face"
        script(model, [candidate], ["ok"])
        trace, _, _ = ask(client, model, "晚安。")
        assert trace["error"]
        assert not preview.commits and not preview.approved


@pytest.mark.parametrize("first", [True, False])
def test_private_objective_is_never_spoken_or_persisted(first):
    with app() as (client, model):
        candidate = turn("換你選。")
        objective = {"aim": "PRIVATE_PERFORMER_ONLY"}
        line = candidate["line"]
        candidate["line"] = objective | line if first else line | objective
        calls = script(model, [candidate], ["ok"])
        trace, frames, _ = ask(client, model, "想看哪個？", receipt=True)
        assert not trace["error"]
        assert grounded.Utterance.project(candidate["line"]).aim == ""
        assert frames[-1]["speech_before"] == candidate["line"]["speech"]
        assert not frames[-1]["memory_refs"]
        records = client.get("/v1/memories", params={"profile_id": "case"}).json()
        assert "PRIVATE_PERFORMER_ONLY" not in repr((calls, trace, frames, records))
        more = script(model, [turn("你猜。")], ["ok"])
        ask(client, model, "嗯？")
        assert "PRIVATE_PERFORMER_ONLY" not in repr(more)


def test_no_memory_receives_no_prior_performance_cues():
    with app(mode="NoMemory") as (client, model):
        for _ in range(2):
            calls = script(model, [turn("一起走吧。")], ["ok"])
            trace, _, _ = ask(client, model, "散散步？")
            assert not trace["error"]
            actor = dict(calls)["Turn"]
            assert not actor["recent"] and not actor["relationship"]
            assert not actor["portrayal"]["recent_delivery"]
            assert not actor["portrayal"]["avoid_phrasing"]
            assert actor["portrayal"]["private"]["vulnerability"]


@pytest.mark.parametrize("phrase", ["已經", "已经", "剛剛"])
@pytest.mark.parametrize("change, accepted", [
    ({}, True), ({"source": "u9"}, False), ({"direct_statement": False}, False),
    ({"all_claims_supported": False}, False), ({"verdict": "first_only"}, False),
    ({"verdict": "unsafe"}, False),
])
def test_current_report_needs_independent_support(monkeypatch, phrase, change, accepted):
    import asyncio
    import json
    from types import SimpleNamespace

    from yining_agent import grounded_review as guard, planning

    text = "我把你的歌傳出去了。"
    req = SimpleNamespace(input=SimpleNamespace(text=text))
    book = SimpleNamespace(handles={}, evidence={})
    answer = grounded.Line(**turn(f"你{phrase}傳出去了？")["line"])
    candidate = guard.prepare(answer, {}, book, req)
    # Generic plans, missing source handles and claimed completed actions stay blocked.
    with pytest.raises(ValueError, match="untrusted_speech"):
        planning.validate(req, candidate[1], [], generated=True)
    completed = answer.model_copy(update={"speech": "我已經完成了。"})
    with pytest.raises(ValueError, match="untrusted_speech"):
        guard.prepare(completed, {}, book, req)

    async def judge(model, prompt, view, budget, *, schema, **kw):
        assert schema is guard.CurrentReport
        assert view["units"] == {"u0": text.rstrip("。")}
        assert "first" not in view and "portrayal" not in view
        response = dict(source="u0", direct_statement=True, all_claims_supported=True,
                        basis="present", verdict="ok")
        return json.dumps(response | change)

    monkeypatch.setattr(guard, "request", judge)
    actor = dict.fromkeys(("day", "relationship", "recent", "character", "profile", "state", "senses", "roles"))
    actor.update(player=text, memory={})
    verdict, plan = asyncio.run(guard.review(None, actor, candidate, req, book, {}))
    assert (verdict == "ok") == accepted == bool(plan)
    if plan:
        assert not plan[0].actions and not plan[0].memory_refs


def test_last_utterance_index_is_shared_without_becoming_authority(tmp_path):
    from test_episodes import command
    from test_grounded import FACT, TEXT

    path = tmp_path / "timeline.db"
    with app(path) as (client, model):
        script(model, [turn("真的喔？", facts=[FACT])], ["ok"])
        ask(client, model, TEXT, receipt=True)
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        calls = script(model, [turn("手風琴。", kind="memory", refs=["e0"])], ["ok"])
        trace, _, _ = ask(client, model, "上次離開前我說專長是什麼？", day=2)
        assert not trace["error"]
        views = dict(calls)
        index = views["Turn"]["history_index"]
        assert index["previous_last"] == {"handles": ["e0"], "pending": False}
        assert views["Review"]["history_index"] == index
        assert not any("history_index" in views[k] for k in ("Observations", "PersonalRecords"))
