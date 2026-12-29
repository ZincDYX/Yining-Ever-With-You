"""Assign each spoken question its own read-only evidence window.

The source reader sees the utterance, never the directory. A candidate
is not an answer: the separate speech vote must still verify the actual
attribute and what was said. A missing candidate affects just that part.
"""
from dataclasses import dataclass

from . import event_scope
from .memory.anchors import folded, locate
from .memory.facts import family_role, owner_candidates, owner_key, recall_owner
from .memory.subjects import possessive
from .review_contracts import QuestionTarget
from .source_scope import _complete_title, recall_subject


@dataclass(frozen=True)
class Part:
    kind: str
    span: str
    owner: str
    period: str
    allowed: frozenset[str]
    domain: str = "any"
    window: str = "any"

    @property
    def missing(self):
        return self.kind == "memory" and not self.allowed


@dataclass(frozen=True)
class QuestionEvidence:
    parts: tuple[Part, ...]

    @property
    def allowed(self):
        return frozenset().union(*(q.allowed for q in self.parts))

    def hints(self, visible=None):
        result = {}
        for i, q in enumerate(self.parts):
            keys = q.allowed if visible is None else q.allowed & visible
            result[f"q{i}"] = dict(kind=q.kind, span=q.span, owner=q.owner, period=q.period,
                                   domain=q.domain, window=q.window, allowed=sorted(keys),
                                   missing=q.kind == "memory" and not keys)
        return result

    def restrict(self, view):
        # Strip links to records outside the union, including projected
        # parent quotations. Never mutate another reviewer's snapshot.
        evidence = event_scope.filter_evidence(view.get("evidence", {}), self.allowed)
        return dict(view, evidence=evidence, question_evidence=self.hints(evidence.keys()))

    def accepts(self, groups):
        """An empty group may admit uncertainty. It never proves an assertion."""
        return (isinstance(groups, (tuple, list)) and len(groups) == len(self.parts)
                and all(isinstance(refs, (tuple, list))
                        and all(isinstance(key, str) and key in part.allowed for key in refs)
                        for part, refs in zip(self.parts, groups)))


def _owner(source, target, span, player):
    """Return a literal, '' for a shared event, or None for a contradiction."""
    labels = {s for s in [*source.subjects, *source.items, source.owner_words,
                          *(t.owner for t in source.targets)] if s and locate(s, player)}
    names = sorted(labels, key=len, reverse=True)
    remaining = folded(span)
    local = {}
    for name in names:
        # Do not count a possessive prefix or part of a longer name twice.
        if folded(name) in remaining:
            local[recall_owner(name)] = locate(name, player)
            for prefix in ("我的", "我", "") if name != "我" else ("",):
                remaining = remaining.replace(prefix + folded(name), "\0")
    word = target.owner.strip()
    if word and not locate(word, player):
        return None
    if word and local and recall_owner(word) not in local:
        return None
    if not word:
        if len(local) > 1:
            return None
        if local:
            word = next(iter(local.values()))
        elif (source.owner in ("player", "other") and len({recall_owner(n) for n in names}) == 1
              and player.index(locate(names[0], player)) < player.index(span)):
            word = names[0]
    if not word:
        return ""
    # A shared subject is admissible only if the input identifies one
    # owner. A detached label cannot redirect one arm of a mixed question.
    if not local and len({recall_owner(n) for n in names}) > 1:
        return None
    name = owner_key(word)
    if name == "我" and span.count("我") == 1 and possessive(span):
        return None
    if len(name) == 1 and name != "我" and not (family_role(name) and _complete_title(name, player)):
        return None
    if not word.startswith("我"):
        for prefix in ("我的", "我"):
            if literal := locate(prefix + word, span):
                return literal
    return locate(word, player)


def _belongs(book, row, owner, span, aliases):
    subject = recall_subject(row)
    if not subject or not owner or book.ambiguous(span, row):
        return False
    if recall_owner(subject) == recall_owner(owner):
        return True
    return bool(len(aliases) == 1 and owner_key(subject) in aliases)


def _select(book, source, span, target, owner, eligible):
    if owner is None:
        return frozenset()
    local = source.model_copy(update=dict(questions=[("memory", span)], event_domain=target.domain,
                                          event_window=target.window))
    binding = event_scope.bind(book, local)
    aliases = owner_candidates(book.rows, owner) if owner and not family_role(owner_key(owner)) else set()
    if len(aliases) > 1:
        aliases = {name for name in aliases if name in folded(span)}
    allowed = set()
    for key, row in eligible.items():
        item = book.evidence.get(key)
        if not item or binding and key not in binding.allowed:
            continue
        if row.kind in ("relationship", "episode"):
            # An event has participants, not a personal attribute owner.
            exact = target.window in ("last_turn", "previous_last") and owner == "我"
            if target.domain == "any" and (target.window == "any" or owner and not exact
                                           or target.period != "current"):
                continue
            if row.kind == "relationship" and not (item.get("source") or "").strip():
                continue
            if row.kind == "episode" and not (item.get("action") or item.get("player_action")):
                continue
        elif not _belongs(book, row, owner, span, aliases):
            continue
        allowed.add(key)
    return frozenset(allowed)


def resolve(book, source, player):
    """No new query or model call. Only narrow the already visible directory."""
    if (not source or source.question != "other" or not source.questions
            or not any(kind == "memory" for kind, _ in source.questions)
            or any(kind not in ("memory", "feeling") for kind, _ in source.questions)):
        return None
    parts, periods = [], {}
    single = sum(k == "memory" for k, _ in source.questions) == 1
    targets = source.targets
    for index, (kind, phrase) in enumerate(source.questions):
        span = locate(phrase, player)
        if not span:
            return None
        if kind == "feeling":
            parts.append(Part(kind, span, "", "current", frozenset()))
            continue
        if targets and len(targets) != len(source.questions):
            parts.append(Part(kind, span, "", "current", frozenset()))
            continue
        target = targets[index] if targets else QuestionTarget()
        if single or not targets:
            # Per-part ranges override broad labels only in a multi-recall
            # request. Never weaken a single question's existing restriction.
            target = target.model_copy(update={
                "domain": source.event_domain if target.domain == "any" else target.domain,
                "window": source.event_window if target.window == "any" else target.window})
        if target.period not in periods:
            periods[target.period] = book.eligible(target.period, 0)
        owner = _owner(source, target, span, player)
        keys = _select(book, source, span, target, owner, periods[target.period])
        if single and (outer := event_scope.bind(book, source)):
            keys &= outer.allowed
        parts.append(Part(kind, span, owner or "", target.period, keys, target.domain, target.window))
    return QuestionEvidence(tuple(parts))
