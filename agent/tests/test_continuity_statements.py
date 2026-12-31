"""A player's words are durable evidence of speech. A suspicion has its own lifetime."""
import asyncio
from datetime import timedelta
import json
from types import SimpleNamespace

import pytest

from test_grounded_affect import admit, coordinator, reading, turn
from yining_agent import agenda, event_scope, grounded, grounded_records, grounded_review
from yining_agent import perspective, question_evidence, working
from yining_agent.memory.context import directory
from yining_agent.psychology.service import open_issues
from yining_agent.source_scope import SourceScope


@pytest.fixture(autouse=True)
def continuity_runtime(monkeypatch):
    monkeypatch.setenv("YINING_AGENT_RUNTIME", "continuity")


def remember_turn(db, req):
    db.execute("""INSERT INTO turns(profile,session,turn,request,date_number,trace,status)
                  VALUES(?,?,?,?,?,?,'done')""",
               (req.profile_id, req.session_id, req.turn_id, req.request_id, req.date_number,
                json.dumps(dict(source=req.input.source))))


def snapshot(core, db, req):
    data = core.psy.snapshot(db, req.profile_id)
    book = directory(db, req.profile_id, data.rows, req.input.text, req.date_number,
                     core.provider.notes, data.now)
    book.event_history = event_scope.snapshot(db, req, book)
    return book


@pytest.mark.parametrize("text", [
    "我室友要去試鏡，特別緊張。",
    "假如我明天要上台，應該會很慌。",
    "我不是說過我擔心複試嗎？",
    "我怕明天失手。這句話是假的。",
    "我說「我很期待演出」。",
    "我有點擔心，" + "好" * 95,
])
def test_personal_context_must_be_a_single_direct_statement(text):
    assert not grounded.personal_source(turn(text))


@pytest.mark.parametrize("consent,confidence,expected", [
    (True, .9, True), (False, .9, False), (True, .6, False),
])
def test_personal_context_never_grants_an_event_or_a_plan(tmp_path, consent, confidence, expected):
    core = coordinator(tmp_path / "first-person.db", notes=consent)
    req = turn("明天我要試鏡，有點緊張。")
    req.input.source, req.input.confidence = "asr", confidence
    with core.store.transaction() as db:
        book = snapshot(core, db, req)
        decision = grounded.settle(dict(facts=[], verified_personal=True), req, book, consent, {})
        core.evidence(db, req, decision=decision)
        assert decision.testimony_recorded is expected
        assert not decision.event and not decision.mind and not decision.commitment
        if expected:
            stored, = core.store.list(db, req.profile_id)
            assert stored.is_statement and stored.event_quote == req.input.text
            assert core.store.delete(db, req.profile_id, stored.id)
        assert not core.store.list(db, req.profile_id, history=True)


@pytest.mark.parametrize("veto", [None, "firsthand", "specific_occasion", "personal_stakes", "safe_standalone",
                                  "timeout", "invalid"])
def test_personal_account_needs_independent_support(tmp_path, monkeypatch, veto):
    from test_continuity_runtime import performance
    from test_episodes import app, ask, command

    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")
    path = tmp_path / "personal.sqlite"
    words = "周末我要跟裁判一起下場，超期待的。"
    with app(path) as (client, model):
        with performance(model, "那我想看。"):
            base = model._complete

            async def complete(job):
                schema = job["response_format"]["json_schema"]
                if schema["name"] == "Observations":
                    assert "personal" in schema["schema"]["properties"]
                    return json.dumps(dict(affect=None, personal=True))
                if schema["name"] == "PersonalEvidence":
                    assert json.loads(job["messages"][-1]["content"]) == {"player": words}
                    if veto == "timeout":
                        raise asyncio.TimeoutError
                    if veto == "invalid":
                        return '{"firsthand":true}'
                    return json.dumps({k: k != veto for k in grounded_records.PersonalEvidence.model_fields})
                return await base(job)

            model._complete = complete
            trace, _, _ = ask(client, model, words, receipt=True)
        assert not trace["error"] and trace["personal_verified"] is (veto is None)
        assert trace["input_receipt"].get("testimony_recorded", False) is (veto is None)
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        with performance(model, "嗯？") as calls:
            ask(client, model, "早。", day=2)
        evidence = dict(calls)["ContinuousTurn"]["memory"]
        if veto is None:
            assert evidence["e0"]["event"] == "statement" and evidence["e0"]["玩家原話"] == words
        else:
            assert not evidence


@pytest.mark.parametrize("words,event,target", [
    ("我對隔壁樂團的主唱有點心動。", "attraction", "主唱"),
    ("我对我们今后要住在哪儿还很犹豫。", "uncertainty", ""),
])
def test_statement_survives_restart_without_upgrading_the_hypothesis(tmp_path, words, event, target):
    path = tmp_path / "visits.sqlite"
    core = coordinator(path)
    req = turn(words)
    profile = req.profile_id
    value = reading(req, event, target=target)
    with core.store.transaction() as db:
        remember_turn(db, req)
        before = core.psy.state(db, profile)
        _, after = admit(core, db, req, value)
        admit(core, db, req, value)
        assert before.relationship["trust"] == after.relationship["trust"]
        assert not open_issues(core.store.list(db, profile))
        appraisal, = core.psy.events(db, profile)
        assert appraisal.kind == event and appraisal.status == "unconfirmed"
        reflection, hypothesis, statement = core.store.list(db, profile)
        assert statement.is_statement and statement.event_quote == words
        assert hypothesis.related_event_ids == [statement.id] and not hypothesis.event_quote
        assert not reflection.perspective.excerpt
        assert statement.id not in after.source_event_ids
    core = coordinator(path)
    core.store.clock = lambda: hypothesis.expires_at + timedelta(seconds=1)
    req = turn("上回临走前我说了什么？", "followup", 2)
    with core.store.transaction() as db:
        book = snapshot(core, db, req)
        assert core.store.by_id(db, profile, [hypothesis.id])[0].status == "expired"
        ref, = book.handles
        item = book.evidence[ref]
        assert (item["event"], item["status"], item["source"]) == ("statement", "observed", words)
        assert event not in json.dumps(item) and "betrayal" not in json.dumps(item)
        assert perspective.views(book.evidence)[ref]["玩家原話"] == words
        assert grounded.timeline(book)[0]["ref"] == ref
        assert working.relationship_arc(book.rows, 2, True)[0][0]["source"] == words
        source = SourceScope(owner="player", presentation="unspecified", event_domain="relationship",
                             event_window="previous_last", questions=[("memory", req.input.text)])
        assert question_evidence.resolve(book, source, req.input.text).allowed == {ref}
        line = SimpleNamespace(kind="memory", refs=[ref], speech="你那時說，" + words)
        plan, chosen = grounded_review.bind(line, book, req)
        assert chosen == [statement] and plan.memory_refs == [statement.id]
        state = core.psy.state(db, profile)
        assert state.relationship["trust"] == before.relationship["trust"]
        assert all(m.status == "unconfirmed" for m in core.psy.events(db, profile))
        cues = agenda.attention(book)
        assert cues == {"statements": [ref]}
        initiative = agenda.next_step(book, state, dict(attention=cues, opportunities={}), {}, True)
        assert initiative["threads"]["alternatives"]["statements"] == [ref]
        assert not initiative["threads"]["open"]
        apology = turn("對不起。", "reply", 2)
        decision, _ = admit(core, db, apology, reading(apology, "apology", link=ref))
        assert not decision.event_recorded
        core.provider.notes = False
        redacted = snapshot(core, db, req)
        assert not redacted.evidence and not redacted.event_history.previous_last.handles
        assert not working.relationship_arc(redacted.rows, 2, False)[0]


@pytest.mark.parametrize("changes", [
    dict(scope="reported"), dict(scope="hypothetical"), dict(confidence=.3),
    dict(target="同事"), dict(quote="我對別人有好感。"),
])
def test_unverified_statements_do_not_create_sources(tmp_path, changes):
    core = coordinator(tmp_path / "unverified.sqlite")
    req = turn("我對校隊的隊長有好感。")
    with core.store.transaction() as db:
        value = reading(req, "attraction", **(dict(target="隊長") | changes))
        admit(core, db, req, value)
        assert not core.store.list(db, req.profile_id)


def test_uncertain_words_cannot_be_removed_from_their_reported_frame(tmp_path):
    core = coordinator(tmp_path / "context.sqlite")
    req = turn("她說過，我對未來有些疑慮。")
    with core.store.transaction() as db:
        admit(core, db, req, reading(req, "uncertainty", quote="我對未來有些疑慮。"))
        assert not core.store.list(db, req.profile_id)


@pytest.mark.parametrize("notes,mode,padding", [(False, "FullSystem", ""), (True, "NoMemory", ""),
                                                 (True, "FullSystem", "從那天起，" * 20)])
def test_no_statement_without_consent_or_a_complete_usable_quote(tmp_path, notes, mode, padding):
    core = coordinator(tmp_path / "omitted.sqlite", notes)
    core.mode = mode
    req = turn(padding + "我很猶豫。")
    with core.store.transaction() as db:
        admit(core, db, req, reading(req, "uncertainty"))
        assert all(not m.event_quote and not m.is_statement for m in core.store.list(db, req.profile_id))
        assert not snapshot(core, db, req).evidence


@pytest.mark.parametrize("operation", ["clear", "statement", "hypothesis"])
def test_forgetting_removes_dependent_estimates_and_evidence(tmp_path, operation):
    core = coordinator(tmp_path / "forget.sqlite")
    req = turn("我最近有點喜歡社團的學長。")
    profile = req.profile_id
    with core.store.transaction() as db:
        initial = core.psy.state(db, profile)
        admit(core, db, req, reading(req, "attraction", target="學長"))
        _, estimate, statement = core.store.list(db, profile)
        if operation == "clear":
            core.store.clear(db, profile)
        else:
            record = statement if operation == "statement" else estimate
            assert not core.store.delete(db, "different_profile", record.id)
            assert core.store.delete(db, profile, record.id)
        assert not core.store.list(db, profile, history=True)
        assert not snapshot(core, db, req).evidence
        assert core.psy.state(db, profile).relationship == initial.relationship


def test_previous_last_is_bound_to_an_actual_turn_even_in_a_crowded_directory(tmp_path):
    core = coordinator(tmp_path / "order.sqlite")
    with core.store.transaction() as db:
        for i in range(9):
            req = turn(f"我對明年的工作調動還在猶豫，這是第{i}次。", f"earlier{i}")
            admit(core, db, req, reading(req, "uncertainty", reliability=None))
        last = turn("我對隔壁工坊的陶藝師有點動心。", "last")
        remember_turn(db, last)
        decision, _ = admit(core, db, last, reading(last, "attraction", target="陶藝師", reliability=None))
        assert decision.event_recorded and not decision.reflection_recorded
        req = turn("我臨走前說的是明年的工作調動嗎？", "ask", 2)
        book = snapshot(core, db, req)
        ref, = book.event_history.previous_last.handles
        assert len(book.handles) == 8 and book.evidence[ref]["source"] == last.input.text
        remember_turn(db, turn("先走了。", "bye"))
        assert not snapshot(core, db, req).event_history.previous_last.handles


@pytest.mark.parametrize("confidence,assessed", [(.90, False), (.93, False), (.95, True)])
def test_two_visits_share_exact_source_across_the_actor_and_reviewer(tmp_path, monkeypatch, confidence, assessed):
    from test_continuity_runtime import performance
    from test_episodes import app, ask, command, state

    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")
    path = tmp_path / "spoken.sqlite"
    words = "我最近對樂團的鼓手有好感。"
    value = reading(turn(words), "attraction", target="鼓手", quote="player", confidence=confidence)
    affect = value.model_dump(exclude={"link"})
    for key, schema in (("appraisal", grounded.AppraisalFields), ("feeling", grounded.FeelingFields)):
        affect[key] = dict(zip(schema.model_fields, affect[key], strict=True))
    with app(path) as (client, model):
        before = state(client)["relationship"]["trust"]
        with performance(model, "我有點在意。", affect=affect):
            first, _, _ = ask(client, model, words, receipt=True)
        receipt = first["input_receipt"]
        assert first["confirmed_input"] and receipt["testimony_recorded"]
        assert receipt["event_recorded"] is assessed and receipt["affect_recorded"] is assessed
        assert first["event_check"] == ("verified" if assessed else "testimony_only")
        command(client, 1, "end")
    with app(path, day=2) as (client, model):
        reply = "你說你對樂團的鼓手有好感。"
        with performance(model, reply, refs=["e0"]) as calls:
            trace, frames, _ = ask(client, model, "我上回最後跟你說了什麼？", day=2, receipt=True)
        assert trace["approved_citations"] == 1 and frames[-1]["speech_before"] == reply
        packets = dict(calls)
        actor, review = packets["ContinuousTurn"], packets["CompactReview"]
        assert actor["memory"]["e0"] == review["evidence"]["e0"]
        assert actor["memory"]["e0"]["玩家原話"] == words
        assert actor["continuity"]["attention"]["statements"] == ["e0"]
        assert review["history_index"]["previous_last"] == dict(handles=["e0"], pending=False)
        assert not packets["Observations"]["parents"]
        assert state(client)["relationship"]["trust"] == before


def test_rejected_performance_commits_only_attested_input(monkeypatch):
    from test_continuity_runtime import performance
    from test_episodes import app, ask, memories, state

    monkeypatch.setenv("YINING_STREAM_REVIEWS", "0")
    words = "我對搬去外地工作的事仍然很猶豫。"
    affect = dict(scope="direct", event="uncertainty", quote="player", target="", confidence=.82,
                  same_day=False, appraisal=None, feeling=None, reliability=None)
    with app() as (client, model):
        before = state(client)
        with performance(model, "你租了新房子。", affect=affect, votes=("unsupported", "unsupported"),
                         replacement="搬家費我幫你付。"):
            trace, _, _ = ask(client, model, words)
        assert trace["error"] and trace["confirmed_input"] and not trace.get("input_pending")
        assert trace["input_receipt"]["testimony_recorded"]
        assert not trace["input_receipt"]["event_recorded"] and not trace["input_receipt"]["affect_recorded"]
        source, = [m for m in memories(client) if m["value"] == "statement"]
        assert source["event_quote"] == words
        assert state(client)["relationship"] == before["relationship"]


@pytest.mark.parametrize("words", [
    "我朋友對阿明有好感。", "我聽說她對阿明有好感。", "有人說我喜歡阿明。",
    "阿明對我心動了。", "我其實沒喜歡過阿明。", "如果我喜歡阿明。",
    "我喜歡阿明嗎？", "她說，我喜歡阿明。", "我對阿明有好感這只是台詞。",
])
@pytest.mark.parametrize("confidence", [.90, .95])
def test_quote_does_not_establish_a_speaker_or_positive_statement(tmp_path, words, confidence):
    core = coordinator(tmp_path / "speaker.sqlite")
    req = turn(words)
    with core.store.transaction() as db:
        decision, _ = admit(core, db, req, reading(req, "attraction", target="阿明", confidence=confidence))
        assert not decision.testimony and not decision.event and not core.store.list(db, req.profile_id)


@pytest.mark.parametrize("consent,confidence,asr,expected", [
    (True, .51, .9, True), (True, .5, .9, False), (True, .93, .5, False), (False, .93, .9, False),
])
def test_testimony_only_does_not_replay_and_can_be_deleted(tmp_path, consent, confidence, asr, expected):
    core = coordinator(tmp_path / "standalone.sqlite", notes=consent)
    req = turn("我有些喜歡隔壁的學長。")
    req.input.source, req.input.confidence = "asr", asr
    value = reading(req, "attraction", target="學長", confidence=confidence)
    with core.store.transaction() as db:
        before = core.psy.state(db, req.profile_id)
        decision, after = admit(core, db, req, value)
        assert decision.testimony_recorded is expected
        assert not decision.mind and not decision.event and not core.psy.events(db, req.profile_id)
        assert after.relationship == before.relationship and after.affect == before.affect
        admit(core, db, req, value)
        rows = core.store.list(db, req.profile_id)
        assert len(rows) == int(expected)
        if expected:
            assert core.store.delete(db, req.profile_id, rows[0].id)
            admit(core, db, req, value)
            assert not core.store.list(db, req.profile_id, history=True)


@pytest.mark.parametrize("words,part,accepted", [
    ("我没和你商量就改了收件时间。", "second", True),
    ("我沒問你便替你答應了。", "second", True),
    ("我寄出了申请但没留下副本。", "first", True),
    ("我把你沒整理好的行李寄走了。", "second", True),
    ("我用你不公开的资料报了名。", "second", True),
    ("我用你不公开的邮箱注册了账号。", "second", False),  # Existing sensitive-input veto.
    ("我拿没过期的凭证换了现金。", "neither", False),
    ("我把你没整理好的行李寄走了。", "first", False),
    ("我没把你没整理好的行李寄走。", None, False),
    ("我把你没整理好的行李放着没动。", None, False),
    ("我把你沒整理好的行李寄走了。這是假的。", "second", False),
    ("我今天没替她做这件事。", None, False),
    ("我没有帮你交申请。", None, False),
    ("我没问过你就没提交申请。", "second", False),
    ("我没问过你就提交了申请。", "first", False),
    ("我没问过你就提交了申请。", "neither", False),
    ("我没问过你就提交了申请。", "invented", False),
    ("我没问过你就提交了申请。", None, False),
    ("我没问你就改了时间，之后又改了时间。", "second", False),
    ("我没改时间，后来我拿走了你的车票。", None, False),
    ("如果我没问过你就提交了申请。", "second", False),
    ("我同事没问过你就提交了申请。", "second", False),
])
def test_independent_review_can_only_narrow_the_attested_action(monkeypatch, tmp_path, words, part, accepted):
    req = turn(words)
    core = coordinator(tmp_path / "action.sqlite")

    async def vote(*args, **kwargs):
        result = grounded_records.IncidentEvidence(
            player_did_it=True, actually_happened=True, affects_partner=True, supported_by_quote=True,
        ).model_dump()
        if part:
            assert kwargs["schema"] is grounded_records.ScopedIncident
            assert all(v in words for v in args[2]["parts"].values())
            result["affirmative"] = part
        return json.dumps(result)

    monkeypatch.setattr(grounded_records, "request", vote)
    candidate = dict(scope="direct", event="disclosure", quote="u0", confidence=.91)
    reported = grounded.resolve_quotes(dict(affect=candidate), words)["affect"]
    trace = {}
    reviewed = asyncio.run(grounded_records.corroborate(None, words, reported, trace))
    with core.store.transaction() as db:
        book = snapshot(core, db, req)
        raw = dict(facts=[], affect=reviewed, corroborated_event="disclosure" if reviewed else None)
        decision = grounded.settle(raw, req, book, True, trace)
        core.evidence(db, req, decision=decision)
        assert decision.event_recorded is accepted
        rows = core.store.list(db, req.profile_id)
        if accepted:
            assert rows[0].event_quote == words and rows[0].value == "disclosure"
        else:
            assert not rows
