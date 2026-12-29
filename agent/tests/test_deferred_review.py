"""Fault injection for the durable admission and review boundary."""
import asyncio
from datetime import timedelta
import json

import httpx
import pytest

from test_input_journal import NOW, request, stage
from test_episodes import Stage, app, ask
from yining_agent import adjudication, answer_parts, deferred, oral
from yining_agent.coordinator import Coordinator, scrub
from yining_agent.memory import MemoryStore, journal
from yining_agent.source_scope import SourceScope


LINE = "我昨天参加了木工课，做了三把白蜡木勺子。"
ITEM = dict(subject="我", domain="experience", attribute="手作", value="木工课", units=["u0", "u1"])


def setup(tmp_path, text=LINE):
    model = Stage()
    stamp = [NOW]
    store = MemoryStore(tmp_path / "review.db", clock=lambda: stamp[0])
    core = Coordinator(store, model, "FullSystem", "unity")
    req = request()
    req.input.text = text
    with store.transaction() as db:
        stage(db, req)
        db.execute("UPDATE turns SET trace='{}'")
    return core, stamp


def fake(model, items, votes, *, during_check=None, kind=None):
    calls = []

    async def complete(job):
        system = job["messages"][0]["content"]
        calls.append(system)
        if deferred.EXTRACT in system:
            return json.dumps(dict(items=items))
        assert deferred.CHECK in system
        if during_check:
            during_check()
        candidates = json.loads(job["messages"][-1]["content"])["items"]
        assert all("domain" not in item for item in candidates.values())
        return json.dumps(dict(votes={
            f"f{i}": dict(kind=kind or items[i]["domain"], supported=v) for i, v in enumerate(votes)
        }))

    model._complete = complete
    return calls


@pytest.mark.parametrize("kind", ["relationship", "revision", "other", "attribute"])
def test_true_quote_is_not_permission_to_reclassify_a_failed_turn(tmp_path, kind):
    core, _ = setup(tmp_path)
    calls = fake(core.provider, [ITEM], [True], kind=kind)
    assert asyncio.run(deferred.recover_one(core))
    assert len(calls) == 2
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")
        assert not journal.pending(db, "player", "one")
        assert json.loads(db.execute("SELECT trace FROM turns").fetchone()[0])["background_review"]["writes"] == []


def test_delivery_failure_review_after_restart_recovers_bound_details_only(tmp_path):
    core, stamp = setup(tmp_path)
    old = core.store
    old.close()
    stamp[0] += timedelta(hours=2)
    restarted = Coordinator(MemoryStore(tmp_path / "review.db", clock=lambda: stamp[0]),
                            Stage(), "FullSystem", "unity")
    calls = fake(restarted.provider, [ITEM], [True])
    assert asyncio.run(deferred.recover_one(restarted))
    assert not asyncio.run(deferred.recover_one(restarted))
    assert len(calls) == 2
    with restarted.store.transaction() as db:
        event, = restarted.store.list(db, "player")
        assert event.created_at == NOW and event.content == LINE.rstrip("。")
        assert not journal.pending(db, "player", "one")
        trace, plan = db.execute("SELECT trace,plan FROM turns").fetchone()
        assert json.loads(trace)["background_review"]["writes"] == ["ADD"]
        assert "木工" not in trace and plan is None
        assert not db.execute("SELECT * FROM steps").fetchall()


@pytest.mark.parametrize("change", [
    dict(units=["u1", "u0"]), dict(units=["u0", "u0"]), dict(units=["u0", "u9"]),
    dict(value="老师"), dict(subject="室友"), dict(units=[]), dict(domain="attribute"),
])
def test_unbound_source_never_becomes_recall_evidence(tmp_path, change):
    core, _ = setup(tmp_path)
    calls = fake(core.provider, [dict(ITEM, **change)], [True])
    asyncio.run(deferred.recover_one(core))
    assert len(calls) == 1
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")
        assert journal.pending(db, "player", "one")


def test_retry_after_failed_protocol_and_revoke_during_transport(tmp_path):
    core, stamp = setup(tmp_path)
    fake(core.provider, [ITEM], [1])
    assert asyncio.run(deferred.recover_one(core))
    assert not asyncio.run(deferred.recover_one(core))
    stamp[0] += timedelta(seconds=5)

    def erase():
        with core.store.transaction() as db:
            scrub(db, "player")

    fake(core.provider, [ITEM], [True], during_check=erase)
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")
        assert not journal.pending(db, "player", "one")
        assert db.execute("SELECT trace FROM turns").fetchone()[0] is None


def test_clear_recovery_work_on_consent_withdrawal(tmp_path):
    core, _ = setup(tmp_path)
    second = Coordinator(core.store, Stage(False), "FullSystem", "unity")
    assert not asyncio.run(deferred.recover_one(second))
    with second.store.transaction() as db:
        assert not journal.pending(db, "player", "one")


@pytest.mark.parametrize("notes", [True, False])
def test_successful_foreground_admission_has_no_stored_queue_copy(notes):
    with app(notes=notes) as (client, model):
        trace, _, body = ask(client, model, "晚风吹起来很舒服。")
        assert bool(trace.get("input_staged")) is notes
        with client.app.state.core.store.transaction() as db:
            assert not journal.pending(db, "case", body["turn_id"])


def test_critic_uses_addresses_of_spoken_answers_not_reconstructed_quotations():
    speech = "他用的是钢笔，你用的是铅笔。"
    parts = [("memory", "我"), ("memory", "他")]
    view = answer_parts.review_view(parts, {"以寧草稿": {"speech": speech, "refs": []}})
    vote = adjudication.SpeechAudit.model_validate(
        dict(personal="none", life=[], roles="aligned", answers=[], grounded="present",
             speech="ok", answer_spans=["a1", "a0"]), context=view)
    assert vote.answer_spans == ["你用的是铅笔", "他用的是钢笔"]
    assert answer_parts.complete(parts, vote.answer_spans, speech)
    scope = SourceScope(owner="mixed", presentation="unspecified", questions=parts)
    assert oral.compatible(view, scope, vote)
    vote.answer_spans = [speech, speech]
    assert not oral.compatible(view, scope, vote)
    assert not oral.compatible(view, None, vote)
    assert not oral.compatible(view, scope.model_copy(update={"presentation": "show"}), vote)


def test_two_answers_can_cover_different_numbers_of_clauses():
    line = "你提過，家裡養了兩隻鳥。現在想起來，我還是蠻開心的。"
    questions = [("memory", "以前呢"), ("feeling", "现在呢")]
    marks = answer_parts.Coverage(answer_map={"q1": "a3", "q0": ["a0", "a1"]})
    assert marks.resolve(questions, line) == ["你提過，家裡養了兩隻鳥", "我還是蠻開心的"]
    for other in (["a0", "a2"], ["a2", "a1"], "a3", "a7", "捏造"):
        marks.answer_map["q0"] = other
        assert not marks.resolve(questions, line)
    assert not answer_parts.Coverage(answer_map={"q1": "a3"}).resolve(questions, line)


def test_late_model_cannot_settle_a_conflict_by_array_order(tmp_path):
    core, _ = setup(tmp_path, "我学的语言是法语，我学的语言是德语。")
    items = [dict(subject="我", attribute="语言", domain="attribute", value=v, units=[f"u{i}"])
             for i, v in enumerate(["法语", "德语"])]
    fake(core.provider, items, [True, True])
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")


def test_consent_revoked_after_extraction_prevents_second_request(tmp_path):
    core, _ = setup(tmp_path)
    calls = []

    async def extract(job):
        calls.append(job)
        with core.store.transaction() as db:
            core.store.clear(db, "player")
        return json.dumps(dict(items=[ITEM]))

    core.provider._complete = extract
    asyncio.run(deferred.recover_one(core))
    assert len(calls) == 1
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")


@pytest.mark.parametrize("text", ["你还记得那趟旅行吗？", "我常去哪家咖啡馆？最喜欢哪张唱片?", "……？"])
def test_explicit_questions_do_not_spend_any_recovery_requests(tmp_path, text):
    core, _ = setup(tmp_path, text)
    calls = fake(core.provider, [ITEM], [True])
    assert asyncio.run(deferred.recover_one(core))
    assert not calls
    with core.store.transaction() as db:
        assert not core.store.list(db, "player")
        assert not journal.pending(db, "player", "one")


@pytest.mark.parametrize("stage_name", ["extract", "review"])
@pytest.mark.parametrize(("code", "reason"), [(429, "rate_limited"), (503, "service_unavailable")])
def test_limited_background_work_survives_restarts_without_exhausting_review(tmp_path, stage_name, code, reason):
    core, stamp = setup(tmp_path)

    async def limit(job):
        if stage_name == "review" and deferred.EXTRACT in job["messages"][0]["content"]:
            return json.dumps(dict(items=[ITEM]))
        response = httpx.Response(code, headers={"Retry-After": "30"},
                                  request=httpx.Request("POST", "http://127.0.0.1/v1"))
        response.raise_for_status()

    for _ in range(4):
        core.provider._complete = limit
        assert asyncio.run(deferred.recover_one(core))
        with core.store.transaction() as db:
            assert db.execute("SELECT attempts FROM mem_input_journal").fetchone()[0] == 0
            trace = json.loads(db.execute("SELECT trace FROM turns").fetchone()[0])
            assert trace["input_pending"] and trace["background_review"]["status"] == reason
            assert not core.store.list(db, "player")
        # Recreating the provider clears its local timer, but the database
        # still knows when this turn may resume.
        core = Coordinator(core.store, Stage(), "FullSystem", "unity")
        stamp[0] += timedelta(seconds=29)
        assert not asyncio.run(deferred.recover_one(core))
        stamp[0] += timedelta(seconds=1)
    fake(core.provider, [ITEM], [True])
    assert asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        record, = core.store.list(db, "player")
        assert record.content == LINE[:-1] and record.created_at == NOW
        assert not journal.pending(db, "player", "one")


def test_shared_foreground_takes_priority_between_calls_without_reextracting(tmp_path):
    core, _ = setup(tmp_path)
    other_turn = asyncio.Event()
    other_turn.set()
    calls = []

    async def complete(job):
        assert not other_turn.is_set()
        calls.append(job)
        if deferred.EXTRACT in job["messages"][0]["content"]:
            other_turn.set()
            asyncio.get_running_loop().call_later(.01, other_turn.clear)
            return json.dumps(dict(items=[ITEM]))
        return json.dumps({"votes": {"f0": {"kind": "experience", "supported": True}}})

    core.provider._complete = complete
    assert not asyncio.run(deferred.recover_one(core, busy=other_turn.is_set))
    assert not calls
    other_turn.clear()
    assert asyncio.run(deferred.recover_one(core, busy=other_turn.is_set))
    assert len(calls) == 2


def test_shutdown_during_transport_releases_the_attempt(tmp_path):
    core, stamp = setup(tmp_path)

    async def cancel(job):
        raise asyncio.CancelledError

    core.provider._complete = cancel
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        assert db.execute("SELECT attempts FROM mem_input_journal").fetchone()[0] == 0
        assert not journal.claim(db, stamp[0])
        assert journal.claim(db, stamp[0] + timedelta(seconds=1)).attempts == 1


def test_busy_provider_does_not_receive_a_probe_per_save(tmp_path, monkeypatch):
    from yining_agent import timing
    from yining_agent.model_request import RateLimited, rate_limited

    a, clock = setup(tmp_path)
    b, _ = setup(tmp_path / "another")
    b.provider = a.provider
    monkeypatch.setattr(deferred, "monotonic", lambda: clock[0].timestamp())
    calls = []

    async def respond(job):
        with timing.attempt():
            calls.append(job)
            if len(calls) < 3:
                raise RateLimited("model_rate_limited")
            return '{"items":[]}'

    a.provider._complete = respond
    for delay in (5, 10):
        assert asyncio.run(deferred.recover_one(a))
        assert not rate_limited(a.provider)
        clock[0] += timedelta(seconds=delay - 1)
        assert not asyncio.run(deferred.recover_one(b))
        clock[0] += timedelta(seconds=1)
    assert asyncio.run(deferred.recover_one(a))
    assert asyncio.run(deferred.recover_one(b))
    assert len(calls) == 4
    assert a.provider._background_gate == deferred._BACKGROUND_READY


def test_recovery_keeps_assertion_next_to_question_but_rejects_its_premise(tmp_path):
    core, _ = setup(tmp_path, LINE + "我参加过漆器展吗？")
    other = dict(ITEM, value="漆器展", units=["u2"])
    calls = fake(core.provider, [ITEM, other], [True])
    asyncio.run(deferred.recover_one(core))
    assert len(calls) == 2
    with core.store.transaction() as db:
        record, = core.store.list(db, "player")
        assert record.content == LINE[:-1]
        assert not journal.pending(db, "player", "one")


@pytest.mark.parametrize("missing", ["omitted", "invalid", "rejected"])
def test_partial_votes_cannot_discard_unexamined_clauses_or_replay_siblings(tmp_path, missing):
    text = LINE + "我同学学的是建筑学。"
    core, stamp = setup(tmp_path, text)
    other = dict(subject="我同学", domain="attribute", attribute="专业", value="建筑学", units=["u2"])
    if missing == "invalid":
        other["units"] = ["u9"]
    items = [ITEM] if missing == "omitted" else [ITEM, other]
    calls = fake(core.provider, items, [True, False] if missing == "rejected" else [True])
    assert asyncio.run(deferred.recover_one(core))
    partial = missing != "rejected"
    with core.store.transaction() as db:
        record, = core.store.list(db, "player")
        assert record.content == LINE[:-1]
        trace = db.execute("SELECT trace FROM turns").fetchone()[0]
        assert "建筑学" not in trace
        review = json.loads(trace)["background_review"]
        assert review["status"] == ("partial" if partial else "checked")
        assert review["unreviewed_units"] == int(partial)
        assert journal.pending(db, "player", "one") is partial
        if partial:
            assert db.execute("SELECT text FROM mem_input_journal").fetchone()[0] == text
            assert json.loads(db.execute("SELECT remaining FROM mem_input_journal").fetchone()[0]) == ["u2"]
    # A missing answer can be reviewed again, a negative vote cannot. Even
    # if the extractor keeps returning the first event, it is never re-voted.
    stamp[0] += timedelta(hours=23)
    assert asyncio.run(deferred.recover_one(core)) is partial
    stamp[0] += timedelta(hours=1)
    assert not asyncio.run(deferred.recover_one(core))
    with core.store.transaction() as db:
        assert not journal.pending(db, "player", "one")
        assert len(core.store.list(db, "player")) == 1
    assert len(calls) == 2 + int(partial)


@pytest.mark.parametrize(("text", "owner"), [
    ("我和同学一起参加了木工课。", "我"),
    ("她参加了木工课。", "她"),
    ("我表姐参加了木工课。", "我"),
    ("我参加了木工课吗？", "我"),
])
def test_background_cannot_grant_disputed_ownership_even_with_positive_vote(text, owner):
    claim = deferred.Item.model_validate(dict(ITEM, subject=owner, units=["u0"]))
    assert claim.bind(text, deferred.source_units(text)) is None


def test_network_loss_after_release_does_not_restart_generation(monkeypatch):
    from yining_agent import model_request, reactions
    from yining_agent.review_stream import ReviewStream
    model = Stage()
    calls = []

    async def broken(job):
        calls.append(job)
        yield '{"speech":"已送出",'
        raise BrokenPipeError()

    review = ReviewStream({"unseen"}, None)
    review.opening = object()
    model.events = broken
    monkeypatch.setattr(reactions, "published", lambda: object())
    with pytest.raises(ValueError, match="incomplete_response"):
        asyncio.run(model_request.request(model, "read", {}, 90, review, retry_trace={}))
    assert len(calls) == 1


def test_background_429_without_header_defers_job_across_restart(tmp_path):
    core, stamp = setup(tmp_path)

    async def busy(job):
        httpx.Response(429, request=httpx.Request("POST", "http://127.0.0.1/v1")).raise_for_status()

    core.provider._complete = busy
    assert asyncio.run(deferred.recover_one(core))
    restored = Coordinator(core.store, Stage(), "FullSystem", "unity")
    calls = fake(restored.provider, [ITEM], [True])
    stamp[0] += timedelta(seconds=59)
    assert not asyncio.run(deferred.recover_one(restored)) and not calls
    stamp[0] += timedelta(seconds=1)
    assert asyncio.run(deferred.recover_one(restored)) and len(calls) == 2
