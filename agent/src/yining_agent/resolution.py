"""Freeze what can support a reply before revising its wording or choosing a prop."""
from dataclasses import dataclass

from . import recall
from .memory.anchors import folded, locate
from .memory.facts import owner_key
from .memory.ledger import slot


def reconcile_period(book, read, review, line):
    """Only widen to a comparison when all selections independently name the same chain."""
    if (not review or not line or not read.recall or read.period != "current"
            or review.period != "history" or review.grounded != "memory" or review.speech != "ok"
            or len(review.answers) < 2 or not set(review.answers) == set(read.select) == set(line.refs)):
        return read
    versions = [book.handles.get(h) for h in review.answers]
    if (all(m and m.kind in ("note", "preference") and not m.expires_at for m in versions)
            and {m.status for m in versions} == {"active", "superseded"}
            and len({(m.entry.subject_id, slot(m)) for m in versions}) == 1):
        return read.model_copy(update={"period": "history"})
    return read


@dataclass(frozen=True)
class EvidenceScope:
    allowed: dict
    required: frozenset
    blocked: frozenset
    clarify: bool

    @classmethod
    def resolve(cls, book, text, read, review):
        timed = book.eligible(read.period, read.day)
        agreed = (set(read.select) & set(review.answers) & timed.keys()
                  if review and read.recall else set())
        qualifier = locate(review.qualifier, text) if review else ""
        allowed, blocked = {}, set()
        for key, row in timed.items():
            ambiguous = book.ambiguous(text, row)
            if ambiguous and key in agreed and len(agreed) == 1:
                # Two independent selections plus an actual distinguishing
                # role, never just a repeated name or the model's paraphrase.
                name = owner_key(row.binding.subject)
                role = owner_key(qualifier)
                peers = {owner_key(m.binding.subject) for m in book.rows if m.binding}
                possible = {p for p in peers if len(role) >= 2 and p.startswith(role)}
                if possible == {name} and len(name) > len(role):
                    ambiguous = False
            if ambiguous:
                blocked.add(key)
            else:
                allowed[key] = book.evidence[key]
        selected = (set(read.select) | set(review.answers if review else [])) & timed.keys()
        clarify = bool(agreed & blocked or read.recall and selected and selected <= blocked)
        return cls(allowed, frozenset(agreed - blocked), frozenset(blocked), clarify)

    def bind(self, line, review):
        """Discard only demonstrably unused extra citations. Never add a missing one."""
        if (not line or not review or not self.required or review.speech != "ok"
                or review.grounded != "memory" or set(review.answers) != self.required
                or not self.required <= set(line.refs) or not self.required <= self.allowed.keys()):
            return line
        extras = set(line.refs) - self.required
        if not extras or not extras <= self.allowed.keys():
            return line
        words = folded(line.speech)
        for key in extras:
            value = self.allowed[key].get("value")
            if not value or folded(value) in words:
                return line
        return line.model_copy(update={"refs": list(dict.fromkeys(review.answers))})

    def repair(self, selected):
        # Never broaden a failed identity match into a different person's facts.
        if self.clarify:
            return {}
        keys = self.required or set(selected)
        return {k: v for k, v in self.allowed.items() if not keys or k in keys}


def align_action(req, read, review, decision, chosen, trace):
    """Only a unique, currently available, cited prop can drive a memory-based gesture."""
    if decision.action and decision.action.type != "point_at":
        return
    if decision.action and not chosen:
        if read.recall or review.request == "recommend":
            decision.action = None
            trace["action_check"] = "missing_reference"
        return
    requested = (read.action in ("recommend", "point_at")
                 and review.request == "recommend" and review.grounded == "memory")
    # A critic can narrow an authorized gesture but can never authorize one.
    if not decision.action and decision.reason != "recommend":
        return
    if decision.reason == "recommend" and review.request == "none":
        trace["action_check"] = "not_requested"
        return
    point = recall.unique_point(req, chosen)
    if decision.action and decision.action != point:
        trace["action_check"] = "conflicting_reference"
        decision.action = None
    elif point and requested and read.target and read.target != point.target_id:
        trace["action_check"] = "conflicting_target"
        decision.action = None
    else:
        decision.action = point
        trace["action_check"] = "cited" if point else "no_unique_visible_target"
