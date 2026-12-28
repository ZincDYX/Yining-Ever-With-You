"""Consent-scoped attributes with identity, replacement provenance and valid time."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from .anchors import folded, locate, open_preference
from .facts import EXPERIENCE, OPEN_PREFERENCE, PROPOSAL, identity, owner_candidates, owner_key, preference_slot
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
    excerpt: str = ""
    proposal: bool = False
    note_domain: str = ""


def slot(record):
    return record.binding.slot if record.binding else record.key


def timeline_key(record):
    # Older saves assigned different random slots to a temporary value and
    # its baseline. Use their exact typed coordinates without rewriting saves.
    if record.source_kind in (EXPERIENCE, PROPOSAL) and record.binding:
        return record.source_kind, record.binding.entity, slot(record)
    if preference_slot(record):
        return "preference", slot(record)
    if record.kind == "note" and record.binding:
        return record.binding.entity, folded(normalize(record.binding.attribute))
    return slot(record)


def apply(store, db, req, fact, consent):
    """A model can propose a link, never silently reassign an existing owner."""
    return _apply(store, db, req, fact, consent, deferred=False)


def apply_deferred(store, db, job, fact: Assertion) -> str:
    """Add an independently reviewed disclosure after consuming its lease in this transaction."""
    if (fact.operation != "add" or fact.previous or fact.proposal
            or fact.subject not in job.text or not fact.literal or not fact.attribute):
        return "CLARIFY"
    # Only a canonical scene preference can have a value different from the
    # exact words. Require a known, source-bound alias in that case as well.
    if not locate(fact.literal, job.text) and not (
            fact.category and any(v == fact.literal and locate(k, job.text) for k, v in POLICY.aliases.items())):
        return "CLARIFY"
    return _apply(store, db, job, fact, True, deferred=True)


def _deferred_event(db, job, fact, rows):
    """Extend only one identified, live quotation. Preserve the original semantic index."""
    if len(fact.excerpt) > 300 or job.text.count(fact.excerpt) != 1:
        return "CLARIFY"
    same = [m for m in rows if m.turn_id == job.turn_id and m.session_id == job.session_id
            and m.binding and (m.content in fact.excerpt or fact.excerpt in m.content
                               or m.binding.literal in fact.excerpt)]
    if not same:
        return None
    old = same[0]
    if (len(same) != 1 or old.source_kind != EXPERIENCE or old.status != "active"
            or old.day != job.date_number or old.binding.subject != fact.subject):
        return "CLARIFY"
    if fact.excerpt in old.content:
        return "NO_OP"
    if fact.excerpt.count(old.content) != 1 or old.binding.literal not in old.content:
        return "CLARIFY"
    _write(db, old.model_copy(update={"content": fact.excerpt}), "EXTEND", job.session_id, job.turn_id)
    return "EXTEND"


def _deferred_attribute(job, fact, known):
    """Late writes cannot shadow a revision under a different generated label."""
    slot_key = fact.category or fact.note_domain
    label = folded(normalize(fact.attribute))
    for old in known:
        same_source = (old.session_id, old.turn_id, old.day) == (job.session_id, job.turn_id, job.date_number)
        if old.source_kind in (EXPERIENCE, PROPOSAL):
            if same_source and fact.literal in old.content:
                return "CLARIFY"
            continue
        prior_slot = preference_slot(old)
        other = folded(normalize(old.binding.attribute if old.binding else old.key))
        if slot_key and prior_slot:
            if slot_key != prior_slot:
                continue
        elif label != other:
            # Distinct prose labels alone cannot establish independent slots
            # after a newer write. Never infer a replacement by similarity.
            stale = not same_source and (old.day > job.date_number or old.updated_at >= job.created_at)
            if stale or label in other or other in label or old.value == fact.literal:
                return "CLARIFY"
            continue
        if old.status == "active" and not old.expires_at and old.value == fact.literal:
            return "NO_OP"
        return "CLARIFY"
    return None


def _apply(store, db, req, fact, consent, *, deferred):
    profile = req.profile_id
    now = req.created_at if deferred else store.now()
    text = req.text if deferred else req.input.text
    subject = identity(fact.subject)
    if not subject:
        return "CLARIFY"
    if not consent and not fact.category:
        return "CONSENT"
    if fact.note_domain and (fact.category or fact.excerpt or fact.subject != "我"
                             or fact.literal not in text
                             or not open_preference(fact.attribute, fact.literal, fact.note_domain)):
        return "CLARIFY"
    rows = store.properties(db, profile, expire=not deferred)
    candidates = owner_candidates(rows, fact.subject)
    if len(candidates) > 1 or (deferred and candidates and folded(subject) not in candidates):
        return "CLARIFY"
    known = [m for m in rows if m.binding and owner_key(m.binding.subject) == folded(subject)]
    entities = {m.binding.entity for m in known}
    if len(entities) > 1:
        return "CLARIFY"
    entity = next(iter(entities), "player" if subject == "我" else _id())
    temporary = fact.operation == "temporary"
    active = [m for m in rows if m.status == "active" and bool(m.expires_at) == temporary]
    prior = next((m for m in active if m.id == fact.previous), None)
    source_kind = OPEN_PREFERENCE if fact.note_domain else "attributed_user_statement"
    # A closed vocabulary is useful for consent-free, canonical preferences only.
    if fact.proposal and (not fact.excerpt or fact.subject != "我" or fact.operation != "add"):
        return "CLARIFY"
    if fact.excerpt:
        # Each observation has its own timeline. Sharing a subject and a
        # topic cannot merge two visits or retire an ordinary property.
        if (fact.category or temporary or not consent or fact.excerpt not in text
                or fact.literal not in fact.excerpt or not fact.proposal and fact.subject not in fact.excerpt):
            return "CLARIFY"
        if deferred:
            result = _deferred_event(db, req, fact, rows)
            if result:
                return result
        source_kind = PROPOSAL if fact.proposal else EXPERIENCE
        occurrences = [m for m in active if m.source_kind == source_kind and m.binding
                       and m.binding.entity == entity]
        if fact.operation == "add":
            if any(m.content == fact.excerpt and m.day == req.date_number for m in occurrences):
                return "NO_OP"
            matches, key = [], "event_" + _id()
        elif (fact.operation == "correct" and prior in occurrences
              and folded(normalize(prior.binding.literal)) == folded(normalize(fact.literal))):
            matches, key = [prior], slot(prior)
        else:
            return "CLARIFY"
    elif fact.category or fact.note_domain:
        if subject != "我" or (fact.category and fact.literal not in POLICY.values.get(fact.category, [])):
            return "CLARIFY"
        key = fact.category or fact.note_domain
        matches = [m for m in active if preference_slot(m) == key]
        # Never silently demote a scene preference or expose an old private
        # note. Crossing that boundary needs a specific, current predecessor.
        if not consent and any(m.kind == "note" for m in matches):
            return "CONSENT"
        if not prior and any((m.kind == "note") != bool(fact.note_domain) for m in matches):
            return "CLARIFY"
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
    if deferred and not fact.excerpt:
        if subject == "我":
            known.extend(m for m in rows if m.kind == "preference" and not m.binding)
        result = _deferred_attribute(req, fact, known)
        if result:
            return result
    if fact.previous and (not prior or prior not in matches):
        return "CLARIFY"
    if len(matches) > 1:
        return "CLARIFY"
    old = matches[0] if matches else None
    if old and fact.excerpt and old.content == fact.excerpt:
        return "NO_OP"
    if old and not fact.excerpt and not temporary and (old.binding.literal if old.binding else old.value) == fact.literal:
        return "NO_OP"
    if old and fact.operation == "add":
        return "CLARIFY"
    if fact.operation == "correct" and not old:
        return "CLARIFY"
    reuse_label = old and old.binding and not fact.excerpt and not fact.note_domain
    attribute = old.binding.attribute if reuse_label else fact.attribute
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
                          content=fact.excerpt or f"{fact.subject} · {attribute} · {fact.literal}",
                          binding=binding, day=req.date_number, created_at=now, updated_at=now,
                          source_ref=req.turn_id, valid_from=now, importance=.8, confidence=.95,
                          source_kind=source_kind,
                          supersedes_id=old.id if old else None,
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
                      and (m.source_kind not in (EXPERIENCE, PROPOSAL) or m.day == day)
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
