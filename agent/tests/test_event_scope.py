"""Event citations must match both what was asked for and when it was said."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from yining_agent import event_scope
from yining_agent.contracts import ROOT, TurnRequest
from yining_agent.coordinator import migrate
from yining_agent.memory import MemoryStore, journal
from yining_agent.memory.context import Directory
from yining_agent.memory.facts import EXPERIENCE
from yining_agent.resolution import EvidenceScope
from yining_agent.review_contracts import SourceWire
from yining_agent.source_scope import QuestionScope, SourceScope


def source(window, category="relationship"):
    return SourceScope(owner="unclear", presentation="unspecified", event_window=window,
                       event_domain=category, questions=[("memory", "还记得吗"), ("feeling", "你怎么想")])


def record(turn, kind="relationship", session="visit", source_kind="semantic"):
    return SimpleNamespace(profile_id="p", session_id=session, turn_id=turn,
                           kind=kind, source_kind=source_kind, binding=None)


def directory():
    rows = dict(e0=record("old"), e1=record("early"), e2=record("end", session="another"),
                e3=record("life", "note", source_kind=EXPERIENCE), e4=record("room", "episode"),
                e5=record("new"), e6=record("usual", "preference"), e7=record("unknown"))
    evidence = {key: dict(day=day, source="original proof")
                for key, day in zip(rows, (1, 2, 2, 2, 2, 3, 1, 2))}
    evidence["e7"]["source"] = ""
    return Directory(list(rows.values()), [], rows, evidence, {}, 3)


def turn(db, key, day=2, channel="text", profile="p"):
    db.execute("""INSERT INTO turns(profile,session,turn,request,date_number,trace,status)
                  VALUES(?, 'visit', ?, ?, ?, ?, 'pending')""",
               (profile, key, key, day, json.dumps(dict(source=channel)) if channel else None))


@pytest.fixture
def history(tmp_path):
    store = MemoryStore(tmp_path / "save.sqlite")
    migrate(store)
    req = TurnRequest.model_validate_json((ROOT / "protocols/turn.json").read_bytes())
    req.profile_id, req.session_id, req.date_number = "p", "visit", 2
    req.turn_id = req.request_id = "end"
    req.input.text = "我还没有还你那份图纸。"
    with store.transaction() as db:
        turn(db, "early")
        turn(db, "end", channel=None)
        assert journal.stage(db, req, datetime.now(timezone.utc), enabled=True)
        turn(db, "idle", channel="ambient")
        turn(db, "other", profile="someone")
        turn(db, "current", day=3)
        req.turn_id = req.request_id = "current"
        req.date_number = 3
        book = directory()
        book.event_history = event_scope.snapshot(db, req, book)
        yield db, req, book


@pytest.mark.parametrize("window", ["previous_last", "last_turn"])
def test_unfinished_last_input_is_not_the_last_available_record(history, window):
    _, req, book = history
    binding = event_scope.bind(book, source(window))
    assert binding.pending and binding.missing and binding.accepts([])
    assert not binding.accepts(["e1"]) and not binding.accepts(["e2"])
    hints = book.event_history.hints()
    assert hints[window] == dict(handles=[], pending=True)
    assert "e7" not in hints["domains"]["relationship"]
    encoded = json.dumps(hints, ensure_ascii=False)
    assert req.input.text not in encoded and "original proof" not in encoded
    assert "another" not in encoded and "early" not in encoded
    # An earlier record remains available to a question about the whole visit.
    assert event_scope.bind(book, source("previous_visit")).accepts(["e1"])


def test_expired_journal_and_incomplete_trace_leave_a_gap(history):
    db, req, book = history
    db.execute("DELETE FROM mem_input_journal")
    db.execute("UPDATE turns SET status='timed_out', trace='{' WHERE turn='end'")
    book.event_history = event_scope.snapshot(db, req, book)
    assert event_scope.bind(book, source("previous_last")).missing
    assert event_scope.bind(book, source("last_turn")).missing


def test_exact_turn_requires_matching_session_and_unrelated_views_are_excluded(history):
    db, req, book = history
    book.handles["e8"] = record("end")
    book.evidence["e8"] = dict(day=2, source="original proof", parents=["e1", "e0"])
    db.execute("DELETE FROM mem_input_journal")
    db.execute("UPDATE turns SET trace=? WHERE turn='end'", (json.dumps(dict(source="asr")),))
    turn(db, "new", day=3)
    turn(db, "look", day=3, channel="gaze")
    book.event_history = event_scope.snapshot(db, req, book)
    previous = event_scope.bind(book, source("previous_last"))
    assert previous.allowed == {"e8"} and not previous.pending
    assert event_scope.bind(book, source("last_turn")).allowed == {"e5"}
    assert event_scope.bind(book, source("previous_last", "life")).missing
    view = dict(evidence=book.evidence, player="what did I say?")
    restricted = previous.restrict(view)
    assert set(restricted["evidence"]) == {"e8"} and not restricted["event_scope"]["missing"]
    assert "parents" not in restricted["evidence"]["e8"]
    projected = {"e8": {"linked_origin": {"ref": "e1", "quote": "earlier"}}}
    assert previous.restrict(dict(evidence=projected))["evidence"] == {"e8": {}}
    assert projected["e8"]["linked_origin"]["ref"] == "e1"
    assert view["evidence"]["e8"]["parents"] == ["e1", "e0"]
    assert previous.restrict(dict(evidence={"e1": {}}))["event_scope"]["missing"]


@pytest.mark.parametrize("window,category,allowed", [
    ("previous_visit", "relationship", {"e1", "e2"}),
    ("previous_visit", "life", {"e3"}),
    ("previous_visit", "scene", {"e4"}),
    ("current_visit", "relationship", {"e5"}),
    ("any", "life", {"e3"}),
    ("previous_last", "any", set()),
])
def test_category_and_visit_intersect_before_both_model_votes(window, category, allowed):
    book = directory()
    book.eligible = lambda period, day: book.handles
    book.ambiguous = lambda text, row: False
    selected = list(book.handles)
    actor = SimpleNamespace(recall=True, day=0, period="history", select=selected)
    judge = SimpleNamespace(answers=selected, qualifier="")
    scope = EvidenceScope.resolve(book, "", actor, judge, source(window, category))
    assert scope.required == set(scope.allowed) == allowed
    assert not scope.clarify and scope.blocked == set(selected) - allowed


def test_source_wire_and_voice_retry_preserve_recall_scope_but_never_grant_it():
    text = "上次告别前我说了哪件事？你还在生气吗？"
    fields = dict(event_window="previous_last", event_domain="relationship")
    wire = SourceWire(owner="unclear", presentation="unspecified", owner_words="", veto_words="",
                      subjects=[], items=[], disclosures=[], premise="", question="other",
                      continuations=[], questions=[dict(kind="memory", span="u0"),
                                                   dict(kind="feeling", span="u1")], **fields)
    parsed = SourceScope.model_validate(wire.project(), context=dict(player=text)).grounded(text)
    retry = QuestionScope(questions=parsed.questions, **fields)
    assert event_scope.bind(directory(), parsed).missing
    assert event_scope.bind(directory(), SourceScope.voice_only(retry)).missing
    assert event_scope.bind(directory(), parsed.model_copy(update=dict(questions=[]))) is None
    assert event_scope.bind(directory(), parsed.model_copy(update=dict(questions=parsed.questions[1:]))) is None
    # Unqualified questions, including revisions and comparisons, keep the
    # ordinary timeline and owner policy even if the last input is missing.
    assert event_scope.bind(directory(), source("any", "any")) is None
