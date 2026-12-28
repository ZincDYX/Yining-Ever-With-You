"""A question may cover a version chain plus unrelated current answers."""
from types import SimpleNamespace as Row

import pytest

from yining_agent import episodes, resolution


def record(uid, subject, attribute, *, previous=None, status="active", until=None):
    return Row(id=uid, supersedes_id=previous, kind="note", expires_at=until, status=status,
               entry=Row(subject_id=subject), binding=Row(slot=attribute))


def compare(rows, *, period="history", action="none", request="none", roles="aligned", refs=None):
    book = Row(handles={m.id: m for m in rows})
    keys = list(book.handles)
    read = episodes.Reading.model_construct(recall=True, period="current", select=keys, action=action)
    review = Row(period=period, speech="ok", grounded="memory", roles=roles,
                 request=request, execution="", answers=keys)
    return resolution.reconcile_period(book, read, review, Row(refs=refs or keys)).period


@pytest.fixture
def versions():
    return [record("a", "p", "color", status="superseded"),
            record("b", "p", "color", previous="a")]


def test_multiple_owners_or_properties_may_accompany_a_verified_chain(versions):
    variants = [[record("c", "q", "color")], [record("c", "p", "size")],
                [record("c", "q", "title", status="superseded"),
                 record("d", "q", "title", previous="c")]]
    for group in variants:
        assert compare(versions + group) == "history"
        assert compare(group + versions[::-1]) == "history"


@pytest.mark.parametrize("fault", [
    dict(period="current"), dict(refs=["a", "c"]), dict(action="recommend"),
    dict(request="recommend"), dict(roles="swapped"),
])
def test_oral_comparison_needs_agreement_and_cannot_choose_an_object(versions, fault):
    assert compare(versions + [record("c", "q", "color")], **fault) == "current"


@pytest.mark.parametrize("fault", [
    dict(status="corrected"), dict(status="expired"), dict(until="future"), dict(status="superseded"),
])
def test_unavailable_sibling_cannot_expand_a_comparison(versions, fault):
    assert compare(versions + [record("c", "q", "color", **fault)]) == "current"


@pytest.mark.parametrize("attribute", ["title", "color"])
def test_no_cross_link_on_matching_or_different_attribute(versions, attribute):
    versions[1].supersedes_id = "other"
    assert compare(versions + [record("c", "q", attribute, previous="a")]) == "current"
