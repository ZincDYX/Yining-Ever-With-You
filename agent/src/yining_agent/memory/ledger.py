"""Consent-scoped attributes with identity, replacement provenance and valid time."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from .anchors import folded
from .facts import identity, owner_candidates, owner_key
from .models import Binding, MemoryRecord, POLICY
from .statements import normalize
from .store import _id, _write


@dataclass(frozen=True)
class Assertion:
    subject: str
    attribute: str
    literal: str
    operation: str
    previous: str = ""
    category: str = ""


def slot(record):
    return record.binding.slot if record.binding else record.key


def timeline_key(record):
    # Older saves assigned different random slots to a temporary value and
    # its baseline. Use their exact typed coordinates without rewriting saves.
    if record.kind == "note" and record.binding:
        return record.binding.entity, folded(normalize(record.binding.attribute))
    return slot(record)


def apply(store, db, req, fact, consent):
    """A model can propose a link, never silently reassign an existing owner."""
    profile = req.profile_id
    now = store.now()
    subject = identity(fact.subject)
    if not subject:
        return "CLARIFY"
    if not consent and not fact.category:
        return "CONSENT"
    rows = store.properties(db, profile)
    if len(owner_candidates(rows, fact.subject)) > 1:
        return "CLARIFY"
    known = [m for m in rows if m.binding and owner_key(m.binding.subject) == folded(subject)]
    entities = {m.binding.entity for m in known}
    if len(entities) > 1:
        return "CLARIFY"
    entity = next(iter(entities), "player" if subject == "我" else _id())
    temporary = fact.operation == "temporary"
    active = [m for m in rows if m.status == "active" and bool(m.expires_at) == temporary]
    prior = next((m for m in active if m.id == fact.previous), None)
    # A closed vocabulary is useful for consent-free, canonical preferences only.
    if fact.category:
        if subject != "我" or fact.literal not in POLICY.values.get(fact.category, []):
            return "CLARIFY"
        key = fact.category
        matches = [m for m in active if m.kind == "preference" and m.key == key]
    else:
        coordinate = entity, folded(normalize(fact.attribute))
        family = [m for m in rows if m.status == "active" and m.kind == "note"
                  and m.binding and timeline_key(m) == coordinate]
        matches = [m for m in family if bool(m.expires_at) == temporary]
        # A predecessor can select an existing version, never change the
        # property being updated just because the owner happens to match.
        # Temporary overrides and enduring values share a property, but each
        # replaces only a version with the same lifetime.
        siblings = matches or family
        key = siblings[0].key if siblings else "field_" + _id()
    if fact.previous and (not prior or prior not in matches):
        return "CLARIFY"
    if len(matches) > 1:
        return "CLARIFY"
    old = matches[0] if matches else None
    if old and not temporary and (old.binding.literal if old.binding else old.value) == fact.literal:
        return "NO_OP"
    if old and fact.operation == "add":
        return "CLARIFY"
    if fact.operation == "correct" and not old:
        return "CLARIFY"
    attribute = old.binding.attribute if old and old.binding else fact.attribute
    revision = "ADD"
    if old:
        correction = fact.operation == "correct"
        revision = "CORRECT" if correction else "UPDATE"
        changes = {"updated_at": now, "status": "corrected" if correction else "superseded"}
        if old.binding:
            changes["binding"] = old.binding.model_copy(update={"until": req.date_number})
        _write(db, old.model_copy(update=changes), revision, req.session_id, req.turn_id)
        if correction:
            store._forget_estimates(db, profile, retired=old)
    binding = Binding(entity=entity, slot=key, subject=fact.subject,
                      attribute=attribute, literal=fact.literal)
    # A turn can mention several people. Each property keeps its own literal
    # and source coordinates so editing a sibling cannot leak the old value.
    record = MemoryRecord(id=_id(), profile_id=profile, session_id=req.session_id, turn_id=req.turn_id,
                          kind="preference" if fact.category else "note", key=key, value=fact.literal,
                          content=f"{fact.subject} · {attribute} · {fact.literal}",
                          binding=binding, day=req.date_number, created_at=now, updated_at=now,
                          source_ref=req.turn_id, valid_from=now, importance=.8, confidence=.95,
                          source_kind="attributed_user_statement", supersedes_id=old.id if old else None,
                          expires_at=now + timedelta(seconds=store.policy.temporary_seconds) if temporary else None)
    _write(db, record, revision, req.session_id, req.turn_id)
    return revision


def timelines(rows):
    """Group effective versions once per snapshot, in reverse insertion order."""
    groups = defaultdict(list)
    for row in rows:
        if row.status in ("active", "superseded") and row.kind in ("note", "preference"):
            groups[timeline_key(row)].append(row)
    return groups


def valid_ids(groups, period, day=0):
    """Use the same validity rules for disclosure to the model and citation checks."""
    selected = set()
    for versions in groups.values():
        overrides = [m for m in versions if m.status == "active" and m.expires_at]
        versions = [m for m in versions if not m.expires_at]
        current = [m for m in versions if m.status == "active"]
        older = [m for m in versions if m.status == "superseded"]
        if period == "day":
            result = [m for m in versions if m.day and m.day <= day and not m.expires_at
                      and (m.binding and (m.binding.until is None or m.binding.until > day)
                           or not m.binding and m.status == "active")]
        elif period == "first":
            result = (older or current)[-1:]
        elif period == "former":
            result = older[:1]  # no evidence for a previous version if there was no change
        elif period == "history":
            result = versions
        elif period == "usual":
            result = current
        else:
            result = overrides[:1] or current
        selected.update(m.id for m in result)
    return selected


def at(rows, period, day=0):
    """Rows are in reverse insertion order. Never equate correction with history."""
    selected = valid_ids(timelines(rows), period, day)
    return [m for m in rows if m.id in selected or m.kind not in ("preference", "note")
            and (period != "day" or m.day == day)]
