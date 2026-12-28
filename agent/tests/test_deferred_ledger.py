"""Independent review can supply missing evidence, never re-open a timeline."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from yining_agent.memory import MemoryStore
from yining_agent.memory.journal import Job
from yining_agent.memory.ledger import Assertion, apply, apply_deferred


STAMP = datetime(2026, 5, 21, tzinfo=timezone.utc)
LEAD = "我参加了版画展"
FULL = LEAD + "，带回两张紫色的明信片"
SOURCE = Job("p", "visit_a", "a", 2, FULL, "asr", STAMP, 2, "lease")
EVENT = Assertion("我", "参展", "版画展", "add", excerpt=FULL)


def admit(store, db, job, fact):
    req = SimpleNamespace(profile_id=job.profile_id, session_id=job.session_id, turn_id=job.turn_id,
                          date_number=job.date_number, input=SimpleNamespace(text=job.text))
    return apply(store, db, req, fact, consent=True)


@pytest.fixture
def store(tmp_path):
    return MemoryStore(tmp_path / "memory.db", clock=lambda: STAMP + timedelta(hours=4))


def test_new_experience_keeps_original_time_and_is_idempotent(store):
    with store.transaction() as db:
        assert apply_deferred(store, db, SOURCE, EVENT) == "ADD"
        assert apply_deferred(store, db, SOURCE, EVENT) == "NO_OP"
        record, = store.list(db, "p")
        assert record.valid_from == record.created_at == record.updated_at == STAMP
        assert record.day == 2 and record.session_id == "visit_a" and record.turn_id == "a"
        assert record.content == FULL


def test_only_extend_content_when_an_independent_reader_indexes_a_different_word(store):
    with store.transaction() as db:
        assert admit(store, db, SOURCE, replace(EVENT, excerpt=LEAD)) == "ADD"
        old, = store.list(db, "p")
        detail = replace(EVENT, attribute="纪念品", literal="明信片")
        assert apply_deferred(store, db, SOURCE, detail) == "EXTEND"
        assert apply_deferred(store, db, SOURCE, detail) == "NO_OP"
        assert apply_deferred(store, db, SOURCE, replace(EVENT, excerpt=LEAD)) == "NO_OP"
        assert store.list(db, "p", history=True) == [old.model_copy(update={"content": FULL})]


@pytest.mark.parametrize("invalid", [
    replace(EVENT, previous="some_id"),
    replace(EVENT, operation="update"),
    replace(EVENT, operation="temporary"),
    replace(EVENT, operation="correct"),
    replace(EVENT, proposal=True),
    replace(EVENT, subject="同事"),
    replace(EVENT, literal="装饰画"),
    replace(EVENT, excerpt=FULL + "来自老师"),
    replace(EVENT, excerpt="参加了版画展"),
])
def test_deferred_never_authorizes_revisions_proposals_or_unbound_words(store, invalid):
    with store.transaction() as db:
        assert apply_deferred(store, db, SOURCE, invalid) == "CLARIFY"
        assert not store.list(db, "p", history=True)


def test_does_not_extend_another_visit_or_change_owner(store):
    with store.transaction() as db:
        previous = replace(SOURCE, turn_id="before", date_number=1, session_id="visit_prev")
        assert admit(store, db, previous, replace(EVENT, excerpt=LEAD)) == "ADD"
        first, = store.list(db, "p")
        assert apply_deferred(store, db, SOURCE, EVENT) == "ADD"
        other = replace(SOURCE, text="我室友说" + FULL)
        assert apply_deferred(store, db, other, replace(EVENT, subject="室友", excerpt=other.text)) == "CLARIFY"
        revised, original = store.list(db, "p", history=True)
        assert original == first and revised.content == FULL


def test_sibling_property_cannot_be_duplicated_in_a_longer_event_quote(store):
    combined = replace(SOURCE, text=LEAD + "，我姐姐喜欢看纪录片")
    with store.transaction() as db:
        assert admit(store, db, combined, replace(EVENT, excerpt=LEAD)) == "ADD"
        assert admit(store, db, combined, Assertion("姐姐", "影视偏好", "纪录片", "add")) == "ADD"
        old = store.list(db, "p")
        assert apply_deferred(store, db, combined, replace(EVENT, excerpt=combined.text)) == "CLARIFY"
        assert store.list(db, "p") == old


def test_older_attribute_does_not_shadow_updated_preference_even_if_label_changes(store):
    old = replace(SOURCE, text="我喜欢喝乌龙茶")
    later = replace(SOURCE, turn_id="later", text="我更喜欢喝燕麦奶")
    with store.transaction() as db:
        pref = Assertion("我", "飲品偏好", "燕麦奶", "add", note_domain="drink")
        assert admit(store, db, later, pref) == "ADD"
        current = store.list(db, "p")
        for claim in (Assertion("我", "喝的", "烏龍茶", "add", category="drink"),
                      Assertion("我", "口味", "乌龙茶", "add")):
            assert apply_deferred(store, db, old, claim) == "CLARIFY"
        assert store.list(db, "p", history=True) == current


@pytest.mark.parametrize("old_label,new_label", [("常住地", "住所"), ("居住区域", "家在哪里")])
def test_later_disclosure_cannot_split_a_predecessor_by_paraphrasing(store, old_label, new_label):
    first = replace(SOURCE, turn_id="first", text="我原来住在北区")
    later = replace(SOURCE, turn_id="next", date_number=3, created_at=STAMP + timedelta(days=1),
                    text="我现在搬到南区了")
    with store.transaction() as db:
        assert admit(store, db, first, Assertion("我", old_label, "北区", "add")) == "ADD"
        before = store.list(db, "p", history=True)
        assert apply_deferred(store, db, later, Assertion("我", new_label, "南区", "add")) == "CLARIFY"
        assert store.list(db, "p", history=True) == before


def test_different_session_with_reused_turn_number_is_not_the_same_source(store):
    recent = replace(SOURCE, session_id="visit_b", date_number=3, text="我一直住在中区")
    old = replace(SOURCE, text="我住在北区")
    with store.transaction() as db:
        assert admit(store, db, recent, Assertion("我", "居住地", "中区", "add")) == "ADD"
        assert apply_deferred(store, db, old, Assertion("我", "住处", "北区", "add")) == "CLARIFY"
        assert [r.value for r in store.list(db, "p")] == ["中区"]


def test_distinct_owners_and_closed_domains_are_not_conflated(store):
    job = replace(SOURCE, text="我喜欢看小说，我室友喜欢喝红茶")
    with store.transaction() as db:
        later = replace(SOURCE, turn_id="later", text="我喜欢喝咖啡")
        assert admit(store, db, later, Assertion("我", "饮料", "咖啡", "add", category="drink")) == "ADD"
        novels = Assertion("我", "阅读", "小說", "add", category="book")
        tea = Assertion("室友", "饮料", "红茶", "add")
        assert apply_deferred(store, db, job, novels) == "ADD"
        assert apply_deferred(store, db, job, tea) == "ADD"
        assert apply_deferred(store, db, job, tea) == "NO_OP"
        assert apply_deferred(store, db, job, replace(tea, attribute="饮料喜好")) == "CLARIFY"
        assert {(r.binding.subject, r.binding.literal) for r in store.list(db, "p")} == {
            ("我", "咖啡"), ("我", "小說"), ("室友", "红茶")}
