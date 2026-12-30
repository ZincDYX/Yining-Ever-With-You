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


@pytest.mark.parametrize("motif", ["needed", "trace", "ritual"])
def test_motif_is_a_delivered_style_not_a_fact_or_an_instruction(tmp_path, motif):
    from test_episodes import command

    path = tmp_path / "acting.db"
    with app(path) as (client, model):
        candidate = turn("我來吧。")
        candidate["line"].update(motif=motif, aim="PRIVATE")
        script(model, [candidate], ["ok"])
        trace, frames, _ = ask(client, model, "想交給你。", receipt=True)
        assert trace["acting_motif"] == motif
        assert "PRIVATE" not in repr((trace, frames))
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        calls = script(model, [turn("好啊。")], ["ok"])
        trace, _, _ = ask(client, model, "還想去散步嗎？", day=2)
        assert not trace["error"]
        assert dict(calls)["Turn"]["portrayal"]["recent_motifs"] == [motif]
        assert not any("recent_motifs" in str(view) for kind, view in calls if kind != "Turn")
        assert motif not in str(dict(calls)["Turn"]["memory"])


@pytest.mark.parametrize("mode", ["NoMemory", "FullSystem"])
def test_no_motif_from_unheard_line(mode):
    with app(mode=mode) as (client, model):
        line = turn("好。")
        line["line"].update(motif="collect")
        script(model, [line], ["ok"])
        trace, _, _ = ask(client, model, "留給你。")
        assert not trace["error"]
        if mode == "NoMemory":
            assert "acting_motif" not in trace
        calls = script(model, [turn("知道了。")], ["ok"])
        ask(client, model, "那我先走。")
        assert "recent_motifs" not in dict(calls)["Turn"]["portrayal"]
        assert "last_exchange" not in dict(calls)["Turn"]


def test_only_completed_position_is_shared_with_review():
    with app() as (client, model):
        candidate = turn("那我想留著。")
        candidate["line"].update(aim="SECRET", motif="trace")
        script(model, [candidate], ["ok"])
        ask(client, model, "我做了一個小布袋。", receipt=True)
        calls = script(model, [turn("還想把它帶出門。")], ["ok"])
        ask(client, model, "然後呢？")
        views = dict(calls)
        assert views["Turn"]["last_exchange"] == views["ImmediateReview"]["last_exchange"] == {
            "player": "我做了一個小布袋。", "yining": "那我想留著。"}
        assert "SECRET" not in repr(calls)
        assert not views["ImmediateReview"]["evidence"]
        assert all("last_exchange" not in views[k] for k in ("Observations", "PersonalRecords"))


def test_interrupted_line_does_not_imply_a_settled_position():
    from yining_agent.portrayal import last_exchange

    earlier = dict(player="要放哪裡？", yining="我想放在窗邊。", cut=False)
    for last in (dict(earlier, cut=True), dict(earlier, player=""), dict(earlier, yining="")):
        assert last_exchange([earlier, last]) is None


def test_rejected_motif_cannot_replace_final_choice():
    with app() as (client, model):
        first, repair = turn("今天回去。"), turn("我會等你。")
        first["line"].update(motif="collect")
        repair["line"].update(motif="rewrite")
        script(model, [first, repair], ["unsupported", "ok"])
        trace, _, _ = ask(client, model, "明天見。", receipt=True)
        assert trace["acting_motif"] == "rewrite"


@pytest.mark.parametrize("noise", ["'，'", '", "', "\n", "*低下頭*"])
def test_serialization_fragments_never_reach_audio(noise):
    with app() as (client, model):
        client.headers["X-Yining-Reaction"] = "1"
        preview = client.app.state.core.preview = Preview()
        script(model, [turn(f"給我。{noise}快點。"), turn("想收起來。")], ["ok"])
        trace, frames, _ = ask(client, model, "想幹嘛？", receipt=True)
        assert trace["speech_issue"] == "untrusted_speech" and trace["repairs"] == 1
        assert frames[-1]["speech_before"] == "想收起來。"
        assert len(preview.started) == 1


@pytest.mark.parametrize("name,temperatures", [
    ("deepseek-chat", (.4, 0)), ("org/DeepSeek-V4.1-Flash", (.4, 0)),
    ("other-structured-model", (None, None)),
])
def test_structured_sampling_separates_dialogue_and_evidence(name, temperatures):
    with app() as (client, model):
        model.model = name
        script(model, [turn("好呀。")], ["ok"])
        events, complete = model.events, model._complete
        seen = {}

        async def streamed(job):
            seen["speech"] = job.get("temperature")
            async for part in events(job):
                yield part

        async def read(job):
            seen[job["response_format"]["json_schema"]["name"]] = job.get("temperature")
            return await complete(job)

        model.events, model._complete = streamed, read
        trace, _, _ = ask(client, model, "去走走？")
        assert not trace["error"]
        assert (seen["speech"], seen["ImmediateReview"]) == temperatures
        assert seen["Observations"] == seen["PersonalRecords"] == temperatures[1]


def test_broken_actor_after_independent_read_keeps_only_verified_input(monkeypatch):
    import asyncio
    from test_grounded import TEXT, FACT

    finished = asyncio.Event()
    observe = grounded.observe

    async def notified(*args):
        result = await observe(*args)
        finished.set()
        return result

    async def partial(job):
        yield '{"line":{'
        await asyncio.wait_for(finished.wait(), timeout=2)
        raise ValueError("incomplete_response")

    monkeypatch.setattr(grounded, "observe", notified)
    with app() as (client, model):
        script(model, [turn("我來聽。", facts=[FACT])], ["ok"])
        preview = client.app.state.core.preview = Preview()
        model.events = partial
        trace, _, _ = ask(client, model, TEXT)
        assert trace["error"] and trace["input_without_draft"]
        assert trace["input_receipt"]["written"] == 1
        assert not preview.commits and "acting_motif" not in trace


@pytest.mark.parametrize("approved", [True, False])
def test_told_moment_with_implicit_owner_requires_independent_attestation(approved):
    import json
    from test_episodes import command

    text = "在展覽上打翻了顏料，整桌都紅了。我到現在還很尷尬。"
    event = dict(subject="我", attribute="展覽經歷", quote="u0", value="打翻了顏料",
                 domain="experience", operation="add", previous="", antecedent="")
    with app() as (client, model):
        script(model, [turn("還好嗎？", facts=[event])], ["ok"])
        normal = model._complete
        votes = []

        async def judge(job):
            if job["response_format"]["json_schema"]["name"] != "Holders":
                return await normal(job)
            votes.append(json.loads(job["messages"][-1]["content"]))
            return json.dumps(dict(readings=[dict(index=0, owner="我", single_person=True,
                                                  independent_assertion=approved)]))

        model._complete = judge
        trace, _, _ = ask(client, model, text, receipt=True)
        assert not trace["error"]
        assert votes[0]["claims"][0]["quote"] == text
        assert trace["scope_approved"] == int(approved)
        assert (trace["claims"] == ["confirmed"]) == approved
        command(client, 1, "end")
        command(client, 1, "next")
        calls = script(model, [turn("嗯。")], ["ok"])
        ask(client, model, "那件事。", day=2)
        memories = dict(calls)["Turn"]["memory"]
        assert any(m.get("source") == text and m.get("experience") for m in memories.values()) == approved


@pytest.mark.parametrize("text", [
    "跌進水裡，我也是聽說的嗎？", "妹妹跌進水裡，她哭了。我很心疼。",
    "要是假裝跌進水裡，我就演完了。", "跌進水裡，大家笑了。",
])
def test_ambiguous_narrative_never_gets_automatic_ownership(text):
    from yining_agent.grounded_facts import Fact, personal_account

    item = Fact(subject="我", attribute="出遊", quote="跌進水裡", value="跌進水裡", domain="experience")
    assert not personal_account(item, text)
