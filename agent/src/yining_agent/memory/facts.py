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
    domain: Literal["drink", "music", "book", "attribute", "experience", "proposal"] = "attribute"


# Use the existing v2 note envelope: a semantic index in the binding, a
# literal topic in entry.value, and one player-authored source in content.
# An event reported in conversation is never a Unity execution receipt.
EXPERIENCE = "reported_experience"
PROPOSAL = "proposed_activity"
OPEN_PREFERENCE = "reported_preference"


PROPERTIES = ("attribute", "drink", "music", "book")
REPORTS = ("experience", "proposal")


def new_claim(claim):
    return (isinstance(claim, Claim) and all(isinstance(v, str) for v in claim)
            and bool(claim.subject and claim.attribute and claim.value)
            and claim.operation == "add" and not claim.previous)


def addition_eligible(claim: Claim) -> bool:
    """An immediate addition may not revise history or bind a reported event."""
    return new_claim(claim) and claim.domain in PROPERTIES


def preference_slot(record):
    """Player preference timeline shared by selectable values and private notes."""
    if record.kind == "preference":
        return record.key
    if (record.kind == "note" and record.source_kind == OPEN_PREFERENCE
            and record.binding and record.binding.subject == "我"):
        return record.key
    return ""


def identity(text):
    name = normalize(text)
    if name == "我":
        return name
    return name.removeprefix("我").removeprefix("的")


def owner_key(text):
    return folded(identity(text))


def family_role(key):
    """Only bare, reduplicable kin titles. Never strip names, ordinals or cousin prefixes."""
    if len(key) in (1, 2) and key[0] in "爸妈哥姐弟妹" and key == key[0] * len(key):
        return key[0] * 2
    return ""


def recall_owner(text):
    """Read-only equivalence. A title must never merge or overwrite stored identities."""
    key = owner_key(text)
    return family_role(key) or key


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


def report_of(subject, topic, excerpt, proposal=False):
    """Both immediate repairs and later recall must use the same source."""
    if proposal:
        return dict(subject=subject, proposal=True, topic=topic, source=excerpt)
    return dict(subject=subject, experience=True, topic=topic, source=excerpt)


def property_of(record):
    """One read path for old preference records, edited values and attributed notes."""
    if record.binding:
        b = record.binding
        if record.source_kind in (EXPERIENCE, PROPOSAL):
            # The label was proposed for retrieval. It is not evidence and
            # must never substantiate the model's own paraphrase.
            return report_of(b.subject, b.literal, record.content, record.source_kind == PROPOSAL)
        return dict(subject=b.subject, attribute=record.entry.attribute, value=record.entry.value, until=b.until)
    if record.kind == "preference":
        return dict(subject="我", attribute=record.entry.attribute, value=record.entry.value, until=None)
    return None
