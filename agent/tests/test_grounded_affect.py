"""One structured reading, real event admission, replay and linked repairs."""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from yining_agent.contracts import ROOT, TurnRequest
from yining_agent.coordinator import Coordinator
from yining_agent.grounded_affect import Affect, apply_affect, decode_affect
from yining_agent.memory import MemoryStore
from yining_agent.memory.context import directory
from yining_agent.psychology.service import relationship_statuses
from yining_agent.semantic import Decision
from yining_agent.structured_output import response_format


def turn(words, key="first", day=1):
    req = TurnRequest.model_validate_json((ROOT / "protocols/turn.json").read_bytes())
    req.turn_id = req.request_id = key
    req.date_number, req.session_id = day, f"visit{day}"
    req.input.text = words
    return req


def reading(req, event="betrayal", **changes):
    values = dict(event=event, scope="direct", quote=req.input.text, confidence=.99,
                  appraisal=[9, -7, 8, 6, 4, 8, 6, 3], feeling=[-3, 4, 6, 5, -2, 6, -4, 0], reliability=-5)
    return Affect.model_validate(values | changes)


def test_strict_wire_and_null_are_usable_without_history():
    spec = response_format(SimpleNamespace(live_format="json_schema"), Affect)["json_schema"]["schema"]
    assert set(spec["required"]) == set(Affect.model_fields)
    req = turn("我出轨了")
    assert apply_affect(decode_affect(None, {}), Decision(), req, {}, [], consent=True, trace={}) == Decision()
    assert decode_affect(reading(req).model_dump(mode="json"), {}) == reading(req)


@pytest.mark.parametrize("changes", [
    dict(feeling=[0] * 7), dict(feeling=[0] * 5 + [-1, 0, 0]), dict(feeling=[0] * 7 + [10]),
    dict(appraisal=[-1] * 8), dict(appraisal=[9, -10, 9, 9, 9, 9, 9, 9]),
    dict(reliability=True), dict(reliability="3"), dict(reliability=-10), dict(confidence=float("nan")),
    dict(event="overnight"), dict(repairs_threat=True), dict(beside=True),
])
def test_scores_cannot_coerce_bad_values_or_overwrite_engine_fields(changes):
    with pytest.raises(ValidationError):
        reading(turn("這件事我一直瞞著你。"), **changes)


@pytest.mark.parametrize("defect", [
    dict(scope="invalid"), dict(confidence=1.1), dict(event="overnight"), dict(quote=None),
    dict(feeling=[0] * 7), dict(feeling=[True] * 8), dict(agency=2),
])
def test_no_salvage_for_invalid_event_evidence_or_malformed_vectors(defect):
    req = turn("我已經有另一個對象了。")
    raw = reading(req).model_dump(mode="json") | dict(reliability=15) | defect
    trace = {}
    assert decode_affect(raw, trace) is None
    assert trace == {"affect_status": "invalid"}


@pytest.mark.parametrize("scores", [
    dict(feeling=[0] * 5 + [-1, 0, 0]), dict(appraisal=[10] * 8), dict(reliability=-10),
])
def test_out_of_range_estimate_retains_event_but_cannot_supply_evidence(scores):
    req = turn("我們在一起時我還和另一個人交往。")
    trace = {}
    raw = reading(req).model_dump(mode="json") | scores
    value = decode_affect(raw, trace)
    result = apply_affect(value, Decision(), req, {}, [], consent=True, trace=trace)
    assert result.event == "betrayal" and result.event_quote == req.input.text and result.mind is None
    assert trace["affect_status"] == "out_of_range" and trace["affect_unavailable"]
    req.input.text = "我沒說過這些話。"
    assert apply_affect(value, Decision(), req, {}, [], consent=True, trace={}) == Decision()


@pytest.mark.parametrize("changes", [
    dict(scope="reported"), dict(scope="question"), dict(scope="recall"), dict(scope="hypothetical"),
    dict(confidence=.5), dict(quote="我在和另一個人交往"), dict(quote="真的"), dict(quote=" "),
    dict(event="apology", link="e7"), dict(event="attraction", target="小雲"),
    dict(event="recall", target="book_01"),
])
def test_unbound_reading_has_no_side_effect_on_an_independent_decision(changes):
    req = turn("我沒有真的去跟別人約會。")
    decision = Decision(reason="recommend")
    result = apply_affect(reading(req, **changes), decision, req, {}, [], consent=True, trace={})
    assert result == Decision(reason="recommend")


@pytest.mark.parametrize("source,confidence", [("ambient", None), ("point", None), ("gaze", None), ("asr", .4)])
def test_sensor_or_unreliable_transcript_cannot_establish_a_confession(source, confidence):
    req = turn("我和別人交往了。")
    req.input.source, req.input.confidence = source, confidence
    assert apply_affect(reading(req), Decision(), req, {}, [], consent=True, trace={}) == Decision()


@pytest.mark.parametrize("words,quote", [
    ("他說「我有另一個對象」。", "我有另一個對象"),
    ("他說「我有另一個對象」。", "他說「我有另一個對象」。"),
    ("我有另一個對象？", "我有另一個對象"),
    ("我有另一個對象？", "我有另一個對象？"),
])
def test_quoted_and_interrogative_sources_cannot_be_clipped_into_a_statement(words, quote):
    req = turn(words)
    assert apply_affect(reading(req, quote=quote), Decision(), req, {}, [], consent=True, trace={}) == Decision()


@pytest.mark.parametrize("words,quote", [
    ("假设有一天，我有了另一段恋情，你会怎么办？", "我有了另一段恋情"),
    ("如果我背叛了你，你會怎麼做", "如果我背叛了你"),
    ("我已經另有對象，這是別人說的台詞。", "我已經另有對象"),
    ("他說，我同時交了兩個對象。", "我同時交了兩個對象。"),
    ("我没有和别人交往。", "我没有和别人交往。"),
    ("我沒這樣說，我已經另有對象。", "我已經另有對象。"),
    ("我有了另一段恋情，这只是个假设。", "我有了另一段恋情"),
])
def test_high_risk_event_cannot_drop_framing_clauses(words, quote):
    req = turn(words)
    trace = {}
    result = apply_affect(reading(req, quote=quote), Decision(), req, {}, [], consent=True, trace=trace)
    assert result == Decision() and trace["event_check"] == "ambiguous_context"


def test_question_in_an_independent_sentence_does_not_erase_a_direct_disclosure():
    req = turn("你今天有空嗎？我確實有另一個對象。")
    value = reading(req, quote="我確實有另一個對象。")
    assert apply_affect(value, Decision(), req, {}, [], consent=True, trace={}).event == "betrayal"


def test_source_keeps_player_spelling_even_if_the_model_uses_traditional_script():
    req = turn("出门记得带伞，我还得开会。")
    value = reading(req, "care", quote="出門記得帶傘")
    result = apply_affect(value, Decision(), req, {}, [], consent=True, trace={})
    assert result.event_quote == "出门记得带伞"


def coordinator(path, notes=True):
    return Coordinator(MemoryStore(path), SimpleNamespace(notes=notes), "FullSystem", "fixture")


def admit(core, db, req, value):
    rows = core.store.context(db, req.profile_id)
    book = directory(db, req.profile_id, rows, req.input.text, req.date_number, core.provider.notes, core.store.now())
    decision = apply_affect(value, Decision(), req, book.handles, book.rows, consent=core.provider.notes, trace={})
    _, state, _ = core.evidence(db, req, decision=decision)
    return decision, state


@pytest.mark.parametrize("notes,padding", [(True, ""), (False, ""), (True, "那天，" * 34)])
def test_missing_score_saves_only_permitted_event_evidence_without_default_points(tmp_path, notes, padding):
    core = coordinator(tmp_path / "event.sqlite", notes)
    req = turn(padding + "這半年我同時有兩段戀情。")
    with core.store.transaction() as db:
        before = core.psy.state(db, req.profile_id)
        decision, after = admit(core, db, req, reading(req, reliability=None))
        event, = core.store.list(db, req.profile_id)
        assert event.linked and decision.event_recorded and not decision.reflection_recorded
        assert event.event_quote == (req.input.text if notes and not padding else "")
        assert after.relationship == before.relationship and after.affect == before.affect


def test_same_wording_can_have_different_subjective_effects_without_third_party_risk(tmp_path):
    core = coordinator(tmp_path / "variation.sqlite")
    req = turn("窗邊那個位置一直是為你留的。")
    with core.store.transaction() as db:
        first, before = admit(core, db, req, reading(req, "care", feeling=[8, 0, 0, 0, 0, 5, 0, 0]))
        req.turn_id = "later"
        second, after = admit(core, db, req, reading(req, "care", feeling=[-4, 0, 0, 0, 0, None, 0, 0]))
        assert first.mind.threat == second.mind.threat == 0
        assert after.affect["joy"] < before.affect["joy"] and after.persistence == before.persistence
        assert len(core.psy.events(db, req.profile_id)) == 2


@pytest.mark.parametrize("event", ["none", "attraction"])
def test_subjective_response_and_third_party_hypothesis_do_not_establish_unreliability(tmp_path, event):
    core = coordinator(tmp_path / "hypothesis.sqlite")
    req = turn("我對小安有點心動。" if event == "attraction" else "我下個月就要搬走了。")
    value = reading(req, event, target="小安" if event == "attraction" else "")
    with core.store.transaction() as db:
        before = core.psy.state(db, req.profile_id)
        _, after = admit(core, db, req, value)
        assert after.affect["anxiety"] > before.affect["anxiety"]
        assert after.relationship["trust"] == before.relationship["trust"]
        assert (after.relationship["cognitive_jealousy"] > before.relationship["cognitive_jealousy"]) == (
            event == "attraction")
        assert not any(m.kind == "relationship" for m in core.store.list(db, req.profile_id))


@pytest.mark.parametrize("valence,accepted", [(0, True), (-8, False)])
def test_zero_weight_does_not_create_an_emotional_impulse_or_trigger_a_retry(tmp_path, valence, accepted):
    core = coordinator(tmp_path / "flat.sqlite")
    req = turn("我們交往時，我還有另一個對象。")
    value = reading(req, appraisal=[9, valence, 9, 7, 5, 0, 0, 8], feeling=[0] * 8, reliability=0)
    with core.store.transaction() as db:
        before = core.psy.state(db, req.profile_id)
        decision, after = admit(core, db, req, value)
        assert decision.event_recorded and decision.reflection_recorded is accepted
        assert after.relationship == before.relationship and after.affect == before.affect
        _, same = admit(core, db, req, value)
        assert same.source_event_ids == after.source_event_ids
        assert len(core.psy.events(db, req.profile_id)) == 1


@pytest.mark.parametrize("target,same_day,day,allowed", [
    ("", False, 1, False), ("", False, 2, True), ("", True, 1, True), ("book_01", True, 2, False),
])
def test_only_a_due_external_promise_can_be_closed_by_testimony(tmp_path, target, same_day, day, allowed):
    core = coordinator(tmp_path / "promise.sqlite")
    req = turn("我答應你把書讀完。" if target else "我答應你去送件。")
    with core.store.transaction() as db:
        admit(core, db, req, reading(req, "promise", target=target, same_day=same_day))
        if day == 2:
            core.psy.record(db, req.profile_id, "visit2", "overnight", "", story_event="overnight")
        req = turn("我辦到了。", "done", day)
        value = reading(req, "fulfillment", link="e0")
        decision, _ = admit(core, db, req, value)
        assert decision.event_recorded is allowed and decision.reflection_recorded is allowed
        rows = core.store.list(db, req.profile_id)
        old = next(m for m in rows if m.value == "promise")
        assert relationship_statuses(rows)[old.id] == ("closed" if allowed else "open")


@pytest.mark.parametrize("parent", ["breach", "betrayal"])
def test_apology_selects_one_unresolved_issue_across_visits_and_replay(tmp_path, parent):
    path = tmp_path / "visits.sqlite"
    core = coordinator(path)
    with core.store.transaction() as db:
        req = turn("我們在一起的這幾個月，我還有另一個對象。")
        admit(core, db, req, reading(req))
        req = turn("當初說好替你送件，我故意沒去。", "later")
        _, before = admit(core, db, req, reading(req, "breach"))
        core.psy.record(db, req.profile_id, "visit2", "overnight", "", story_event="overnight")
    core = coordinator(path)
    req = turn("我為沒送件的事道歉。" if parent == "breach" else "我為同時交往的事向你道歉。", "sorry", 2)
    with core.store.transaction() as db:
        rows = core.store.context(db, req.profile_id)
        book = directory(db, req.profile_id, rows, req.input.text, 2, True, core.store.now())
        ref, old = next((k, m) for k, m in book.handles.items() if m.value == parent)
        value = reading(req, "apology", link=ref, appraisal=[9, 6, 9, 5, 4, 7, 9, 2],
                        feeling=[1, -3, -1, -4, 2, 5, 0, 8], reliability=8)
        confirmed, after = admit(core, db, req, value)
        assert confirmed.parent == old.id and confirmed.mind.date == 2
        assert confirmed.mind.repairs_threat is (parent == "betrayal")
        assert after.affect["relief"] > before.affect["relief"]
        assert after.relationship["trust"] == before.relationship["trust"]
        for axis in ("cognitive_jealousy", "emotional_jealousy"):
            assert (after.relationship[axis] < before.relationship[axis]) is (parent == "betrayal")
        rows = core.store.list(db, req.profile_id)
        assert relationship_statuses(rows)[old.id] == "acknowledged"
        assert apply_affect(value, Decision(), req, book.handles, rows, consent=True, trace={}) == Decision()
        db.execute("DELETE FROM mem_snapshots WHERE profile_id=?", (req.profile_id,))
        rebuilt = core.psy.state(db, req.profile_id)
        assert rebuilt.relationship == after.relationship and rebuilt.affect == after.affect
