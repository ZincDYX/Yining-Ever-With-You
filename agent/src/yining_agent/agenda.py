"""Rebuild open threads from linked events and real presentation/action receipts."""
from collections import defaultdict
from dataclasses import dataclass

from .contracts import CATALOG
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
    execution: str = ""


def valid_execution(execution):
    action, _, target = execution.partition("@")
    return target in CATALOG and action in CATALOG[target].actions


def observed(rows):
    return {(m.session_id, m.turn_id, f"{m.key}@{m.value}") for m in rows
            if m.kind == "episode" and m.observation and m.status == "active"}


def goals(db, profile, rows, day):
    """A proposed plan cannot close itself. Speech needs delivery, actions need success."""
    open_goals = {}
    results = observed(rows)
    states = defaultdict(list)
    if any(m.perspective and m.perspective.progress == "pursue" for m in rows):
        for turn, state in db.execute("SELECT turn,state FROM steps WHERE profile=?", (profile,)):
            states[turn].append(state)
    for m in reversed(rows):
        p = m.perspective
        if not p or p.progress == "none":
            continue
        if p.progress == "propose" and p.initiative:
            open_goals[m.id] = Goal(m.id, p.initiative, p.opportunity, p.deadline, "open", 0, p.plan_execution)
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
            steps = states[m.turn_id]
            if old.execution:
                complete = (m.session_id, m.turn_id, old.execution) in results
            else:
                # A successful incidental gesture is no proof the player heard
                # a conversational goal. Keep legacy failed actions retryable.
                complete = p.delivered and all(s == "succeeded" for s in steps)
            if complete:
                del open_goals[old.source]
                continue
            status = "interrupted"
            if steps and not all(s == "succeeded" for s in steps):
                status = "pending" if any(s in ("accepted", "running") for s in steps) else "failed"
        open_goals[old.source] = Goal(old.source, old.text, p.opportunity or old.opportunity,
                                    max(p.date + 1, p.deadline), status, tries, old.execution)
    # Include future goals as context but never treat them as due opportunities.
    ordered = sorted(open_goals.values(), key=lambda x: (x.due > day, x.attempts, x.due))
    return {f"g{i}": item for i, item in enumerate(ordered[:6])}


def project(tasks, day, objects=()):
    available = {f"{verb}@{obj['id']}" for obj in objects for verb in obj["actions"]}
    return {key: dict(intent=t.text, opportunity=t.opportunity, due=t.due,
                      available=t.due <= day and t.status != "pending"
                      and (not t.execution or t.execution in available),
                      requires=t.execution, attempts=t.attempts, progress=t.status)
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
        if m.value in ("breach", "betrayal", "breakup", "mistake"):
            status = "acknowledged" if m.id in addressed else "unresolved"
        # Never reconstruct an activity or a player's words from an event label.
        items.append((m, dict(event=m.value, day=m.day or (p.date if p else 0),
                              source=source, status=status)))
    return items


def commitment_key(proposed, reviewed, *, same_visit=False):
    """An object bound to a future promise grants no present execution right."""
    targets = {t for t in (proposed, reviewed) if t}
    if not targets:
        # A same-day report may close an external task. In-room objects
        # still require actual observations and never inherit this exception.
        return "visit_unspecified" if same_visit else "next_unspecified"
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
