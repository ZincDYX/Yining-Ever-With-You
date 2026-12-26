"""One draft contract for extraction and independent review, one identity per owner."""
from typing import Literal, NamedTuple

from .anchors import folded
from .statements import normalize


class Claim(NamedTuple):
    # Five-element arrays from earlier providers remain valid at the input boundary.
    subject: str
    attribute: str
    value: str
    operation: Literal["add", "update", "correct", "temporary"]
    previous: str
    domain: Literal["drink", "music", "book", "attribute"] = "attribute"


def identity(text):
    name = normalize(text)
    if name == "我":
        return name
    return name.removeprefix("我").removeprefix("的")


def owner_key(text):
    return folded(identity(text))


def owner_candidates(rows, span):
    """Match a role or a name at a boundary, never part of another word."""
    short = owner_key(span)
    if len(short) < 2:
        return set()
    names = {owner_key(m.binding.subject) for m in rows
             if m.binding and m.status == "active"}
    return {name for name in names if name.startswith(short) or name.endswith(short)}


def unique_owner(rows, span):
    """A shortened role can resolve only one owner, never an arbitrary nearest turn."""
    matches = owner_candidates(rows, span)
    return next(iter(matches)) if len(matches) == 1 else None


def property_of(record):
    """One read path for old preference records, edited values and attributed notes."""
    if record.binding:
        b = record.binding
        return dict(subject=b.subject, attribute=record.entry.attribute, value=record.entry.value, until=b.until)
    if record.kind == "preference":
        return dict(subject="我", attribute=record.entry.attribute, value=record.entry.value, until=None)
    return None
