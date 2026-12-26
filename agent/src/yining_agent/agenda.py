"""Rebuild open threads from linked events and real presentation/action receipts."""
from dataclasses import dataclass

from .psychology.evidence import LABELS
from .psychology.service import _timeline, is_scene_target, needs_receipt, verified_records


@dataclass(frozen=True)
class Goal:
    source: str
    text: str
    opportunity: str
    due: int
    status: str
    attempts: int


def goals(db, profile, rows, day):
    """A proposed plan cannot close itself. Speech needs delivery, actions need success."""
    open_goals = {}
    for m in reversed(rows):
        p = m.perspective
        if not p or p.progress == "none":
            continue
        if p.progress == "propose" and p.initiative:
            open_goals[m.id] = Goal(m.id, p.initiative, p.opportunity, p.deadline, "open", 0)
            continue
        old = open_goals.get(p.task_ref)
        if not old:
            continue
        if p.progress == "drop":
            del open_goals[old.source]
            continue
        tries = old.attempts
        status = "deferred"
        if p.progress == "pursue":
            tries += 1
            steps = [r[0] for r in db.execute("SELECT state FROM steps WHERE profile=? AND turn=?",
                                             (profile, m.turn_id))]
            if (steps and all(s == "succeeded" for s in steps)) or (not steps and p.delivered):
                del open_goals[old.source]
                continue
            status = "interrupted"
            if steps:
                status = "pending" if any(s in ("accepted", "running") for s in steps) else "failed"
        open_goals[old.source] = Goal(old.source, old.text, p.opportunity or old.opportunity,
                                    max(p.date + 1, p.deadline), status, tries)
    # Include future goals as context but never treat them as due opportunities.
    ordered = sorted(open_goals.values(), key=lambda x: (x.due > day, x.attempts, x.due))
    return {f"g{i}": item for i, item in enumerate(ordered[:6])}


def project(tasks, day):
    return {key: dict(intent=t.text, opportunity=t.opportunity, due=t.due,
                      available=t.due <= day and t.status != "pending", attempts=t.attempts, progress=t.status)
            for key, t in tasks.items()}


def events(rows, consent):
    """One provenance projection for writer, interpreter and judge, including old saves."""
    impressions = {(r.session_id, r.turn_id): r.perspective for r in rows if r.perspective}
    issues = [r for r in rows if r.kind == "relationship" and r.source_kind != "date"
              and r.value in LABELS]
    # These closures represent objective evidence. Acknowledgement does not erase distress.
    addressed = {p for m in issues if m.value == "apology" for p in m.related_event_ids}
    timeline = _timeline(rows)
    closed = {ref for event in timeline if event.kind in ("fulfillment", "breach")
              for ref in event.evidence_refs[1:]}
    items = []
    for m in verified_records(issues, timeline):
        p = impressions.get((m.session_id, m.turn_id))
        source = p.excerpt if consent and p else ""
        status = "observed"
        if m.value == "promise":
            status = "closed" if m.id in closed else "open"
        if m.value in ("breach", "betrayal", "mistake"):
            status = "acknowledged" if m.id in addressed else "unresolved"
        # Never reconstruct an activity or a player's words from an event label.
        items.append((m, dict(event=m.value, day=m.day or (p.date if p else 0),
                              source=source, status=status)))
    return items


def commitment_key(proposed, reviewed):
    """An object bound to a future promise grants no present execution right."""
    targets = {t for t in (proposed, reviewed) if t}
    if not targets:
        return "next_unspecified"
    if len(targets) == 1:
        target = targets.pop()
        if is_scene_target(target):
            return "next_" + target
    return "next_unresolved"


def parent_for(kind, selected, handles, candidates):
    targets = {"apology": ("unresolved",), "fulfillment": ("open",), "breach": ("open",)}
    if kind not in targets:
        return None
    eligible = {m.id for m, info in candidates if info["status"] in targets[kind]}
    record = handles.get(selected)
    if record and record.id in eligible:
        return record.id
    return None
