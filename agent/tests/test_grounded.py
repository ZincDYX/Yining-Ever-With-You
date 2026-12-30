"""The streaming release, receipt and later retrieval share one evidence view."""
import asyncio
import json

import pytest

from test_episodes import app, ask, command, memories
from yining_agent import grounded


def turn(speech, *, kind="now", refs=(), facts=(), affect=None):
    line = dict(speech=speech, kind=kind, refs=list(refs), face="happy", tone="gentle", strength=.6,
                gesture="nod", gaze="player")
    return dict(line=line, facts=list(facts), affect=affect)


def script(model, answers, checks):
    model.live_format = "json_schema"
    logs = []
    pending = answers[0] if answers else None

    async def stream(job):
        name = job["response_format"]["json_schema"]["name"]
        logs.append((name, json.loads(job["messages"][-1]["content"])))
        assert name == "Turn"
        raw = json.dumps({"line": answers.pop(0)["line"]}, ensure_ascii=False)
        for start in range(0, len(raw), 5):
            yield raw[start:start + 5]
            await asyncio.sleep(0)

    async def complete(job):
        name = job["response_format"]["json_schema"]["name"]
        logs.append((name, json.loads(job["messages"][-1]["content"])))
        if name == "Observations":
            assert "character" not in logs[-1][1] and "line" not in logs[-1][1]
            return json.dumps({"affect": pending["affect"]})
        if name == "PersonalRecords":
            assert set(logs[-1][1]) == {"player", "units", "memory", "recent_player"}
            rows = []
            for fact in pending["facts"]:
                row = dict(fact)
                domain = row.pop("domain")
                row["kind"] = {"experience": "past_occurrence", "proposal": "shared_proposal"}.get(domain, "property")
                old = row.pop("previous")
                if old:
                    row["operation"] += ":" + old
                rows.append(row)
            return json.dumps({"facts": rows})
        if name == "Line":
            return json.dumps(answers.pop(0)["line"])
        assert name == ("Review" if logs[-1][1]["evidence"] else "ImmediateReview")
        return json.dumps(dict(basis="cited" if logs[-1][1]["evidence"] else "present", verdict=checks.pop(0)))

    model.events = stream
    model._complete = complete
    return logs


@pytest.fixture(autouse=True)
def runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "grounded")
    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")


TEXT = "我的專長是手風琴。"
FACT = dict(subject="我", attribute="專長", quote="u0", value="手風琴", domain="attribute",
            operation="add", previous="", antecedent="")


def test_reopen_and_recall(tmp_path):
    path = tmp_path / "test.db"
    with app(path) as (c, m):
        logs = script(m, [turn("欸，好想聽你彈一首。", facts=[FACT])], ["ok"])
        tr, frames, _ = ask(c, m, TEXT)
        assert not tr["error"] and tr["input_receipt"]["written"] == 1
        assert sum(kind == "Observations" for kind, _ in logs) == 1
        assert sum(kind == "PersonalRecords" for kind, _ in logs) == 1
        assert [kind for kind, _ in logs if kind not in {"Observations", "PersonalRecords"}] == ["Turn", "ImmediateReview"]
        assert frames[-1]["speech_before"] == "欸，好想聽你彈一首。"
        command(c, 1, "end")
    with app(path, day=2) as (c, m):
        logs = script(m, [turn("手風琴呀，我還想聽。", kind="memory", refs=["e0"])], ["ok"])
        tr, frames, _ = ask(c, m, "我上次跟你說我擅長什麼？", day=2)
        assert not tr["error"] and len(tr["retrieved"]) == 1
        assert tr["approved_kind"] == "memory" and tr["approved_citations"] == 1
        assert dict(logs)["Turn"]["memory"]["e0"] == dict(logs)["Review"]["evidence"]["e0"]
        assert frames[-1]["memory_refs"] == tr["retrieved"]


def test_veto_does_not_erase_input_or_grant_replacement_write():
    with app() as (c, m):
        logs = script(m, [turn("你送過我一張船票。", facts=[FACT]), turn("能再說一次嗎？")],
                      ["unsupported", "unsupported"])
        tr, _, _ = ask(c, m, TEXT)
        assert tr["error"] and tr["input_receipt"]["written"] == 1
        assert sum(kind == "Observations" for kind, _ in logs) == 1
        assert sum(kind == "PersonalRecords" for kind, _ in logs) == 1
        assert [kind for kind, _ in logs if kind not in {"Observations", "PersonalRecords"}] == ["Turn", "ImmediateReview", "Line", "ImmediateReview"]
        assert len([r for r in memories(c) if r["kind"] == "note"]) == 1


def test_no_recall_without_an_existing_ledger_entry():
    with app() as (c, m):
        logs = script(m, [turn("你喜歡紫色。", kind="memory", refs=["e3"]),
                          turn("你能再告訴我嗎？", kind="uncertain")], ["ok"])
        tr, frames, _ = ask(c, m, "你記得我最喜歡什麼色彩嗎？")
        assert frames[-1]["speech_before"] == "你能再告訴我嗎？"
        assert sum(kind == "Observations" for kind, _ in logs) == 1
        assert sum(kind == "PersonalRecords" for kind, _ in logs) == 1
        assert [kind for kind, _ in logs if kind not in {"Observations", "PersonalRecords"}] == ["Turn", "Line", "ImmediateReview"]
        assert tr["repairs"] == 1 and not tr["retrieved"]


def test_companion_scoring_failure_does_not_discard_a_fact():
    with app() as (c, m):
        script(m, [turn("你什么时候开始学的？", facts=[FACT], affect={"bad": True})], ["ok"])
        tr, _, _ = ask(c, m, TEXT)
        assert tr["affect_status"] == "invalid"
        assert tr["input_receipt"]["written"] == 1


def test_duplicate_keys_cannot_supersede_accepted_data():
    with pytest.raises(ValueError, match="duplicate_field"):
        json.loads('{"line": {}, "line": {}}', object_pairs_hook=grounded._unique)


@pytest.mark.parametrize("vote,updated", [([True], True), ([False], False), ([], False)])
def test_only_a_supported_replacement_may_retire_the_original(tmp_path, vote, updated):
    path = tmp_path / "version.db"
    with app(path) as (c, m):
        script(m, [turn("好啊，下次帶來吧。", facts=[FACT])], ["ok"])
        ask(c, m, TEXT)
        command(c, 1, "end")
    with app(path, day=2) as (c, m):
        word = "我剛才說錯了，我的專長是中提琴。"
        new = dict(FACT, operation="correct", previous="e0", value="中提琴", quote="u1")
        logs = script(m, [turn("好想聽你演奏。", facts=[new])], ["ok"])
        check = m._complete

        async def verify(job):
            if job["response_format"]["json_schema"]["name"] == "RevisionCheck":
                packet = json.loads(job["messages"][-1]["content"])
                assert packet["changes"][0]["old"]["value"] == "手風琴"
                return json.dumps(dict(supported=vote))
            return await check(job)

        m._complete = verify
        tr, _, _ = ask(c, m, word, day=2)
        assert not tr["error"] and tr["revision_votes"] == [updated]
        assert tr["input_receipt"]["written"] == int(updated)
        assert sum(kind == "Observations" for kind, _ in logs) == 1
        assert sum(kind == "PersonalRecords" for kind, _ in logs) == 1
        assert [kind for kind, _ in logs if kind not in {"Observations", "PersonalRecords"}] == ["Turn", "ImmediateReview"]
        assert not tr.get("input_pending")


def test_publish_after_speech_vote_before_state_tail():
    from test_verified_opening import Preview
    with app() as (c, m):
        c.headers["X-Yining-Reaction"] = "1"
        preview = c.app.state.core.preview = Preview()
        answer = turn("我想聽你彈一首。", facts=[FACT])
        script(m, [answer], ["ok"])
        complete = m._complete

        async def observe(job):
            if job["response_format"]["json_schema"]["name"] == "Observations":
                await asyncio.wait_for(preview.approval.wait(), timeout=1.)
                assert len(preview.commits) == 1
            return await complete(job)

        m._complete = observe
        tr, frames, _ = ask(c, m, TEXT)
        assert not tr["error"] and tr["oral_release_ms"] < tr["input_ready_ms"]
        assert len(preview.commits) == 1 and tr["input_receipt"]["written"] == 1
        assert frames[-1]["speech_before"] == answer["line"]["speech"]


def test_a_read_only_exchange_does_not_admit_an_old_handle():
    with app(mode="NoMemory") as (c, m):
        logs = script(m, [turn("我記得你愛紅茶。", kind="memory", refs=["e0"]),
                          turn("你想喝什麼？", kind="uncertain")], ["ok"])
        tr, _, _ = ask(c, m, "我最想喝什麼？")
        assert dict(logs)["Turn"]["memory"] == {} and not tr["retrieved"]
        assert not tr["input_receipt"]["written"]


def test_facts_keep_original_indices_if_one_quote_has_no_support():
    with app() as (c, m):
        script(m, [turn("下次彈給我聽。", facts=[dict(FACT, value="口琴"), FACT])], ["ok"])
        tr, _, _ = ask(c, m, TEXT)
        assert tr["claims"] == ["unbound", "confirmed"]
        assert tr["input_receipt"]["written"] == 1


@pytest.mark.parametrize("bad", ["e0", "u42", "u001", "player", "我", None, 0, [], {}])
def test_source_handles_cannot_refer_to_another_namespace_or_raw_text(bad):
    data = turn("好。", facts=[dict(FACT, quote=bad), FACT], affect={"quote": bad})
    output = grounded.resolve_quotes(data, TEXT)
    assert output["facts"][0] is None
    assert output["facts"][1]["quote"] == TEXT[:-1]
    assert output["affect"]["quote"] == (TEXT if bad == "player" else None)
    assert data["facts"][1]["quote"] == "u0"


def test_schema_defaults_or_bad_antecedent_cannot_turn_into_a_new_attribute():
    partial = dict(FACT)
    del partial["operation"]
    output = grounded.resolve_quotes(turn("好。", facts=[partial, dict(FACT, antecedent="u1")]), TEXT)
    assert output["facts"] == [None, None]


def test_cited_claims_reuse_original_spelling_and_isolate_multiple_owners():
    text = "我姐姐擅长黑管。她最喜欢紫色。我擅长手风琴。"
    facts = [dict(FACT, subject="我姐姐", attribute="喜欢的颜色", quote="u1", value="紫色", antecedent="u0"),
             dict(FACT, quote="u2", value="手风琴")]
    output = grounded.resolve_quotes(turn("好。", facts=facts, affect={"quote": "u2"}), text)
    assert output["facts"][0]["antecedent"] == "我姐姐擅长黑管"
    assert output["facts"][0]["quote"] == "她最喜欢紫色"
    assert output["facts"][1]["quote"] == output["affect"]["quote"] == "我擅长手风琴"


def test_same_typed_evidence_reaches_speaker_and_review(tmp_path):
    path = tmp_path / "view.db"
    with app(path) as (c, m):
        favorite = dict(FACT, value="綠茶", attribute="飲品偏好", domain="drink")
        script(m, [turn("下次一起喝。", facts=[favorite])], ["ok"])
        tr, _, _ = ask(c, m, "我最喜歡綠茶。")
        assert tr["input_receipt"]["written"] == 1
        command(c, 1, "end")
    with app(path, day=2) as (c, m):
        logs = script(m, [turn("你最愛綠茶。", kind="memory", refs=["e0"])], ["ok"])
        tr, _, _ = ask(c, m, "我平時喜歡哪種飲料？", day=2)
        assert not tr["error"]
        assert dict(logs)["Turn"]["memory"]["e0"]["domain"] == "drink"
        assert dict(logs)["Turn"]["memory"]["e0"] == dict(logs)["Review"]["evidence"]["e0"]


def test_named_ratings_do_not_depend_on_wire_key_order_or_assign_defaults():
    mood = dict(relief=2, anxiety=4, persistence=None, anger=3, sadness=1, calmness=-1, joy=-3, closeness=-2)
    impact = dict(agency=5, relevance=7, reserve=1, certainty=9, valence=-5, coping=2, threat=0, intensity=4)
    raw = dict(scope="direct", event="none", quote="player", confidence=.94, appraisal=impact,
               feeling=mood, reliability=-3)
    answer = turn("嗯。", affect=raw)
    decision = grounded.decode_affect(grounded.resolve_quotes(answer, TEXT)["affect"], {})
    assert decision.appraisal == (7, -5, 9, 5, 2, 4, 0, 1)
    assert decision.feeling == (-3, 3, 1, 4, -1, None, -2, 2)
    del mood["anger"]
    trace = {}
    assert grounded.decode_affect(grounded.resolve_quotes(answer, TEXT)["affect"], trace) is None
    assert trace["affect_status"] == "invalid"


@pytest.mark.parametrize("score", [0, 6])
def test_a_zero_vector_is_observable_without_program_supplied_emotion(score):
    feelings = dict.fromkeys(grounded.FeelingFields.model_fields, 0)
    appraisal = dict.fromkeys(grounded.AppraisalFields.model_fields, 0)
    feelings["joy"] = score
    appraisal["relevance"] = score
    affect = dict(scope="direct", event="none", quote="u0", confidence=.96, appraisal=appraisal,
                  feeling=feelings, reliability=0, target="", same_day=False)
    with app() as (c, m):
        script(m, [turn("好呀。", affect=affect)], ["ok"])
        tr, _, _ = ask(c, m, "我們下午一起曬太陽吧。")
        assert tr["nonzero_assessment"] is bool(score)


def test_invalid_observer_cannot_rewrite_reviewed_line():
    with app() as (c, m):
        script(m, [turn("好呀。", facts=[FACT])], ["ok"])
        complete = m._complete

        async def observe(job):
            if job["response_format"]["json_schema"]["name"] == "Observations":
                return json.dumps({"line": {}, "facts": [FACT], "affect": None})
            return await complete(job)

        m._complete = observe
        tr, frames, _ = ask(c, m, TEXT)
        assert tr["observer_unavailable"] and tr["incomplete_input"]
        assert frames[-1]["speech_before"] == "好呀。"
        assert tr["input_receipt"]["written"] == 1  # independently bound personal fact


def test_only_same_turn_visible_relationship_assessments_are_attached():
    from types import SimpleNamespace as Item

    def event(session, turn, status="active"):
        return Item(status=status, session_id=session, turn_id=turn, perspective=None)

    def rated(session, turn, day, status="active"):
        row = event(session, turn, status)
        feeling = grounded.FeelingFields(joy=-1, sadness=3, anger=0, anxiety=2, calmness=0, relief=0,
                                         persistence=7, closeness=-1)
        row.perspective = Item(feeling=feeling, date=day)
        return row

    book = Item(day=3, handles={"e0": event("a", "1"), "e1": event("a", "2"), "e2": event("b", "3"),
                               "e3": event("a", "4"), "e4": event("a", "5")},
                rows=[rated("a", "1", 2), rated("X", "2", 2), rated("b", "3", 1),
                      rated("a", "4", 2, "deleted"), rated("a", "5", 2)],
                evidence={f"e{i}": dict(event="care", day=2) for i in range(4)})
    book.evidence["e4"] = {"subject": "我", "day": 2}
    assert grounded.timeline(book) == [
        {"ref": "e0", "day": 2, "shift": {"joy": -1, "sadness": 3, "anxiety": 2}}]


def test_foreign_keys_for_relationships_exclude_profile_notes_and_other_dates():
    view = dict(day=2, memory={
        "e0": dict(day=1, status="active", subject="我"),
        "e1": dict(day=1, status="unresolved", event="dismissal"),
        "e2": dict(day=3, status="open", event="promise"),
        "e3": dict(day=1, status="resolved", event="breach"),
        "e4": dict(day=2, status="open", event="promise"),
        "e5": dict(day=2, status="open", subject="我"),
        "u0": dict(day=1, status="unresolved", event="mistake"),
    })
    assert grounded.parent_choices(view) == {"e1": "unresolved", "e4": "open"}


@pytest.mark.parametrize("parents", [(), (("e0", "unresolved"), ("e4", "open"))])
def test_only_eligible_relationships_are_decodable(parents):
    from pydantic import ValidationError
    from yining_agent.structured_output import response_format

    schema = grounded.observation_contract(parents)
    contract = response_format(type("Provider", (), {"live_format": "json_schema"}), schema)
    fields = contract["json_schema"]["schema"]["$defs"]["CitedAffect"]["properties"]
    assert "link" not in fields
    expected = {"apology:e0", "breach:e4", "fulfillment:e4"} if parents else set()
    assert {e for e in fields["event"]["enum"] if ":" in e} == expected
    data = dict(scope="direct", quote="u0", confidence=.95, target="", same_day=False,
                appraisal=None, feeling=None, reliability=None)
    for event in expected | {"disclosure", "none", "breach"}:
        assert schema.model_validate(dict(affect=dict(data, event=event))).affect.event == event
    for event in ("apology", "fulfillment", "disclosure:e0", "breach:e0", "apology:e4", "apology:e7"):
        with pytest.raises(ValidationError):
            schema.model_validate(dict(affect=dict(data, event=event)))


@pytest.mark.parametrize("event,link", [
    ("apology:e2", "e2"), ("fulfillment:e0", "e0"), ("breach:e0", "e0"), ("breach", ""),
    ("disclosure", ""), ("disclosure:e2", None), ("fulfillment:e2", None), ("apology:e0", None),
    ("apology:e1", None), ("apology:", None), ("apology", None), ("apology:e2:e0", None),
])
def test_observer_revalidates_an_event_even_when_provider_ignores_schema(monkeypatch, event, link):
    packet = dict(player="是我说的。", day=2, units={"u0": "是我说的"}, relationship=[], state={},
                  memory={"e0": dict(day=1, event="promise", status="open"),
                          "e1": dict(day=1, event="disclosure", status="acknowledged"),
                          "e2": dict(day=2, event="disclosure", status="unresolved")})

    async def produce(*args, **kwargs):
        return json.dumps(dict(affect=dict(event=event, scope="direct", quote="u0", confidence=.96,
                                           target="", same_day=False, appraisal=None, feeling=None, reliability=None)))

    monkeypatch.setattr(grounded, "request", produce)
    trace = {}
    result = asyncio.run(grounded.read_affect(None, packet, trace))
    if link is None:
        assert result is None and trace["affect_status"] == "invalid"
    else:
        assert result["link"] == link and result["event"] == event.partition(":")[0]
