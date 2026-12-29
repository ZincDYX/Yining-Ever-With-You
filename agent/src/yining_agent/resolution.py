"""Freeze what can support a reply before revising its wording or choosing a prop."""
from dataclasses import dataclass

from . import event_scope, recall
from .contracts import Intent
from .memory import MemoryRecord
from .memory.anchors import folded, locate
from .memory.facts import owner_key, recall_owner
from .memory.ledger import slot
from .source_scope import recall_subject


def authored_answer(scene, read, review, line, scope):
    """A discovery is not itself the source of the object's backstory."""
    if (not review or not line or scope.required or scope.clarify
            or read.who != "question" or read.action != "none" or line.task or line.refs
            or review.answers or review.request != "none" or review.execution
            or review.speech != "ok" or review.roles != "aligned" or review.grounded != "present"):
        return False
    if getattr(review, "_authored", False):
        return bool(review.life_keys and (not getattr(line, "history", None)
                    or set(line.history) == review.life_keys))
    if not review.scene_id:
        return False
    span = review.scene_span.strip()
    if len(span) < 6:
        return False
    return any(obj["id"] == review.scene_id and any(
        isinstance(obj.get(key), str) and span in obj[key] for key in ("canon", "background", "keepsake"))
        for obj in scene["objects"])


def revision_only(read, vote, source):
    """A predecessor identifies the record to update, not a request to recite it.

    Narrow the response only on independently grounded statements. All existing
    confidence, ownership and version checks still apply to the proposed write.
    """
    if (not source or not source.disclosures or source.questions or source.premise
            or source.question != "other" or source.presentation != "unspecified"
            or read.who not in ("self", "other") or read.event != "none" or read.action != "none"
            or read.plan[0] != "none" or vote.preference_request != "unknown"
            or not read.facts or not (read.recall or read.select)):
        return False
    # The extractor may need several versions to locate a predecessor.
    # Its search window is not an oral request to recite those versions.
    # Narrow a historical search only for a pure, current speaker revision.
    if read.period != "current" and (
            read.period != "history" or read.who != "self"
            or not all(f.operation in ("update", "correct") and f.subject == "我" for f in read.facts)
            or set(vote.direct) != set(range(len(read.facts)))):
        return False
    previous = {fact.previous for fact in read.facts if fact.operation in ("update", "correct")}
    return bool(previous and "" not in previous and set(read.select) <= previous
                and set(vote.approved) == set(range(len(read.facts)))
                and all(any(locate(fact.value, clause) for clause in source.disclosures) for fact in read.facts))


def present_exchange(read, review, line, decision, permission):
    """Do not turn a disclosure or a request for her opinion into a memory test."""
    if (not line or not review or read.action != "recommend" or review.request != "none"
            or review.grounded != "present" or review.answers or review.execution
            or line.refs or read.select or read.event != "none" or decision.action):
        return False
    disclosure = read.who == "self" and decision.accepted and permission != "choose"
    return permission == "character" or bool(disclosure)


def confirmed_parent(book, read, decision):
    """A verified relationship link is context, not a new recall question."""
    parent = book.handles.get(read.link)
    if (not parent or not decision.parent or parent.id != decision.parent or decision.event != read.event
            or read.recall or read.select or read.action != "none" or read.who != "self" or decision.action):
        return ""
    return read.link


def named_targets(text):
    from .contracts import CATALOG
    return {key for key, item in CATALOG.items() if locate(item.name, text)}


def named_point(req, read, permission):
    """Resolve literal identity only. A candidate carries no permission to act."""
    from .contracts import CATALOG
    from .planning import allowed
    from .semantic import direct_request
    text = req.input.text
    if (req.input.source not in ("text", "asr") or permission != "unknown"
            or read.who not in ("self", "question") or read.facts or read.event != "none"
            or read.select or read.recall or read.action != "point_at" or read.confidence < .85
            or read.target not in CATALOG or not direct_request(text)):
        return None
    names = named_targets(text)
    candidate = Intent(type="point_at", target_id=read.target)
    return candidate if names == {read.target} and allowed(req, candidate) else None


def plain_inspection(source):
    """No claim about an owner, history or other oral task."""
    return bool(source and source.question == "other" and not source.questions and not source.disclosures
                and source.owner == "unclear" and not source.owner_words and not source.premise)


def named_inspection(req, read, decision, source):
    """A literal, visible, unambiguous candidate. This does not grant permission."""
    from .contracts import CATALOG
    from .planning import allowed
    from .semantic import direct_request

    text = req.input.text
    if not source or source.presentation == "voice" or source.questions or source.premise or source.disclosures:
        return None
    if source.presentation == "unspecified":
        # Missing presentation evidence cannot also repair an uncertain
        # interpretation, an unresolved owner or an unapproved actuator.
        if not (decision.action and read.confidence >= .85 and plain_inspection(source)):
            return None
    elif not (plain_inspection(source) or source.owner == "character" and source.question in ("other", "biography")):
        return None
    if not (req.input.source in ("text", "asr") and direct_request(text)
            and read.who in ("self", "question") and read.action == "inspect"
            and read.target in CATALOG and not read.recall and read.event == "none" and not read.link
            and not read.select and not read.facts and not decision.accepted and not decision.event
            and not decision.links and not decision.reason):
        return None
    matches = named_targets(text)
    candidate = Intent(type="inspect", target_id=read.target)
    if decision.action and decision.action != candidate:
        return None
    return candidate if matches == {read.target} and allowed(req, candidate) else None


def independent_inspection(req, read, review, line, decision, source, *, permission="unknown"):
    """Keep an independently authorized visual action, never its rejected aside."""
    from .semantic import direct_request

    action = decision.action
    if not action or not line or not review or action.type not in ("inspect", "point_at"):
        return False
    if action.type == "point_at":
        # Pointing at the wrong item can implicitly answer a question. Require
        # a single literal, visible target and no dependency on a memory.
        if (not source or source.items or review.answer_spans or decision.reason
                or named_point(req, read, permission) != action):
            return False
    return bool(
        plain_inspection(source) and source.presentation == "show"
        and req.input.source in ("text", "asr") and direct_request(req.input.text)
        and read.who in ("self", "question") and read.confidence >= .85 and not read.recall
        and read.event == "none" and not read.facts and not read.select and not read.link
        and not decision.accepted and not decision.links and not decision.event
        and read.action == action.type and read.target == action.target_id
        and not line.refs and not line.task and not review.answers and review.request == "none"
        and review.roles == "aligned" and review.speech in ("ok", "unsupported")
        and not review.execution)


def requires_receipt(req, read, review, line, decision):
    """An explicit, independent command may act silently and speak only after a receipt."""
    action = decision.action
    if (not action or not line or not review or req.input.source not in ("text", "asr")
            or read.who not in ("self", "question") or read.recall or read.event != "none"
            or read.facts or read.select or line.refs or line.task or decision.links
            or review.answers or review.request != "none" or review.roles != "aligned"
            or review.speech not in ("ok", "premature") or review.grounded != "present"):
        return False
    from .semantic import direct_request
    expected = "toggle" if read.action in ("lamp_on", "lamp_off") else read.action
    return (read.target == action.target_id and expected == action.type
            and direct_request(req.input.text))


def reconcile_period(book, read, review, line):
    """Widen only for unanimously selected, independently supported comparisons."""
    if (not review or not line or not read.recall or read.period != "current"
            or review.period != "history" or review.grounded != "memory" or review.speech != "ok"
            or len(review.answers) < 2 or not set(review.answers) == set(read.select) == set(line.refs)):
        return read
    versions = [book.handles.get(h) for h in set(review.answers)]
    if (not all(m and m.kind in ("note", "preference") and not m.expires_at for m in versions)
            or {m.status for m in versions} != {"active", "superseded"}):
        return read
    if len({(m.entry.subject_id, slot(m)) for m in versions}) == 1:
        return read.model_copy(update={"period": "history"})
    # A second person or property may have only a current value. That
    # cannot establish the former value of a different person or property.
    if (read.action != "none" or getattr(review, "request", None) != "none"
            or review.execution or review.roles != "aligned"):
        return read
    live = {(m.entry.subject_id, slot(m)): m for m in versions if m.status == "active"}
    if len(live) != sum(m.status == "active" for m in versions):
        return read
    for prior in versions:
        if prior.status == "superseded":
            current = live.get((prior.entry.subject_id, slot(prior)))
            if not current or current.supersedes_id != prior.id:
                return read
    return read.model_copy(update={"period": "history"})


@dataclass(frozen=True)
class EvidenceScope:
    allowed: dict
    required: frozenset
    blocked: frozenset
    clarify: bool

    @staticmethod
    def named_people(timed, agreed, source, text, review, read):
        """A per-person reading can resolve a collapsed owner label for speech only.

        Legacy readings keep their ordinary owner checks. A disputed list
        cannot turn a mixed label into permission to use every person's row.
        """
        if not source or not read.recall or len(source.subjects) < 2:
            return None
        if (source.owner == "character" or source.question != "other" or source.presentation == "show"
                or read.action != "none" or not review or review.roles != "aligned" or review.execution
                or review.request != "none" or review.speech != "ok" or review.grounded != "memory"
                or len(agreed) < 2 or not agreed == set(read.select) == set(review.answers)):
            return set()
        owners = source.memory_subjects(text)
        if (source.owner == "player" and "我" not in owners
                or source.owner == "other" and recall_owner(source.owner_words) not in owners):
            return set()
        selected = {k: recall_owner(subject) for k in agreed if (subject := recall_subject(timed[k]))}
        return agreed if selected.keys() == agreed and set(selected.values()) == owners else set()

    @staticmethod
    def named_item(row, key, agreed, source, text, review, read):
        """An attribute on an object need not be stored under the speaker.

        Only the exact noun in the unaided reading can identify the item.
        Both record selections and a literal value are still required. This
        never transfers ownership, permits a gesture, or resolves a homonym.
        """
        if (key not in agreed or row.kind != "note" or source.owner != "player"
                or source.presentation == "show" or read.action != "none"
                or review.roles != "aligned" or review.request != "none" or review.execution
                or review.grounded != "memory" or review.speech != "ok"):
            return False
        return any(folded(item) == folded(row.binding.subject) and locate(item, text)
                   for item in source.items)

    @staticmethod
    def origin(evidence, child):
        """Return only a direct, verified antecedent visible in this projection."""
        from .event_recovery import linked_sources

        item = evidence.get(child, {})
        parents = item.get("parents", ())
        if (not isinstance(parents, (tuple, list)) or len(parents) != 1
                or not isinstance(parents[0], str) or parents[0] not in evidence):
            return None
        key = parents[0]
        origin = evidence[key]
        if (item.get("status") not in ("observed", "acknowledged", "unresolved")
                or not all(isinstance(row.get("source"), str) and row["source"].strip()
                           and type(row.get("order")) is int and type(row.get("day", 0)) is int
                           for row in (item, origin))
                or origin.get("day", 0) > item.get("day", 0)):
            return None
        return key if linked_sources(evidence, {child, key}) == (key, child) else None

    @classmethod
    def resolve(cls, book, text, read, review, source=None):
        timed = book.eligible(read.period, read.day)
        binding = event_scope.bind(book, source)
        outside = set()
        if binding:
            outside = timed.keys() - binding.allowed
            timed = {k: row for k, row in timed.items() if k in binding.allowed}
        agreed = (set(read.select) & set(review.answers) & timed.keys()
                  if review and read.recall else set())
        people = cls.named_people(timed, agreed, source, text, review, read)
        qualifier = locate(review.qualifier, text) if review else ""
        allowed, blocked = {}, set()
        for key, row in timed.items():
            if people is not None and recall_subject(row):
                excluded = key not in people
            else:
                excluded = (source and read.recall and source.excludes(row, text)
                            and not cls.named_item(row, key, agreed, source, text, review, read))
            if excluded:
                blocked.add(key)
                continue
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
        return cls(allowed, frozenset(agreed - blocked), frozenset(blocked | outside), clarify)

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

    def can_unlink(self, read, source, line, vote):
        """Only a stationary, non-factual reaction may be rechecked without references."""
        if (not source or source.question != "other" or source.questions or source.premise
                or source.presentation == "show" or read.recall or read.select or read.action != "none"):
            return False
        if (self.required or self.clarify or not line.refs or not set(line.refs) <= self.allowed.keys()
                or line.history or line.task or line.move != "speak"
                or line.movement != "stay" or line.gaze not in ("player", "away")):
            return False
        return (vote.grounded == "present" and vote.roles == "aligned" and vote.speech == "ok"
                and not vote.answers and not vote.life and not vote.execution and vote.request == "none")

    def repair(self, selected):
        # Never broaden a failed identity match into a different person's facts.
        if self.clarify:
            return {}
        # A partial intersection only proves the common subset. The
        # question may cover additional people or attributes.
        keys = set(selected) | self.required
        # Expand before trimming. A later look-up inside the already narrowed
        # correction cannot recover the original testimony. Never follow a
        # second edge, and never promote context into a required citation.
        origins = {self.origin(self.allowed, h) for h in keys}
        keys.update(origins - {None})
        return {k: v for k, v in self.allowed.items() if not keys or k in keys}


@dataclass(frozen=True)
class ChoiceReceipt:
    """A selection proven without treating the actor's words as evidence."""
    action: Intent
    evidence: MemoryRecord

    @classmethod
    def prove(cls, req, read, review, decision, scope, source, book, trace):
        from .semantic import direct_request

        if not (source and source.owner == "player" and source.presentation == "show"
                and req.input.source in ("text", "asr") and direct_request(req.input.text)
                and trace.get("action_authorized") and trace.get("preference_request") == "choose"
                and read.action in ("recommend", "point_at") and read.recall
                and read.who in ("self", "question") and read.confidence >= .85
                and read.event == "none" and not read.facts and not decision.accepted
                and read.period in ("current", "usual") and review and review.request == "recommend"
                and review.roles == "aligned" and review.period in ("", "current", "usual")
                and review.speech not in ("owner", "time", "ooc")):
            return None
        # The intersection can hide an additional, disputed selection.
        if (scope.clarify or len(scope.required) != 1
                or set(read.select) != scope.required or set(review.answers) != scope.required):
            return None
        record = book.handles[read.select[0]]
        if (record.status != "active" or record.entry.subject_id != "player"
                or record.entry.category != "preference"):
            return None
        point = recall.unique_point(req, [record])
        if (not point or read.target and read.target != point.target_id
                or decision.action and decision.action != point):
            return None
        if read.action == "point_at" and decision.action != point:
            return None
        if read.action == "recommend" and decision.reason != "recommend":
            return None
        return cls(point, record)


async def omitted_choice(req, read, review, decision, scope, source, book, trace, confirm):
    """Resolve a missing proposal, never a veto of a proposed action.

    The input audit examines the proposed action and the user's request
    separately. With no proposal, an explicit selection request can still be
    proved by a fresh reading of the words alone. Nothing in the rejected
    performance can grant permission, name the target or be played.
    """
    from . import semantic

    text = req.input.text
    if (read.action != "none" or read.target or decision.action or decision.reason
            or trace.get("action_authorized") is not False
            or trace.get("preference_request") != "choose" or "gesture_confirmed" in trace
            or trace.get("ignored_optional") in ("action", "target")
            or not source or source.owner != "player" or source.presentation != "show"
            or req.input.source not in ("text", "asr") or not semantic.direct_request(text)
            or semantic.INSTRUCTION.search(text) or semantic.FORBIDDEN.search(text)):
        return None
    if (read.who not in ("self", "question") or read.confidence < .85
            or read.event != "none" or decision.event or read.facts or decision.accepted
            or trace.get("invalid_claims") or trace.get("incomplete_input")
            or read.period not in ("current", "usual") or not review
            or review.roles != "aligned" or review.period not in ("", "current", "usual")
            or review.speech in ("owner", "time", "ooc") or review.grounded not in ("memory", "present")
            or len(read.select) != 1 or read.select != review.answers):
        return None

    # The actor may have omitted the recall flag, or the first reviewer
    # may not have named an answer until the wording was revised. Resolve
    # again only inside the frozen evidence set, never across a conflict.
    key = read.select[0]
    if scope.clarify or key not in scope.allowed or scope.required - {key}:
        return None
    if not read.recall or (trace.get("repairs") and not scope.required):
        lookup = read.model_copy(update={"recall": True})
        scope = EvidenceScope.resolve(book, text, lookup, review, source)
    if scope.clarify or scope.required != {key}:
        return None
    record = book.handles[key]
    if (record.status != "active" or record.entry.subject_id != "player"
            or record.entry.category != "preference"):
        return None
    point = recall.unique_point(req, [record])
    if not point or review.execution and review.execution != f"{point.type}@{point.target_id}":
        return None

    # Share the negative vote as well: repairing wording cannot retry a
    # denied gesture via a different path or a weaker owner check.
    vote = await confirm(text)
    approved = bool(vote and vote.owner == "player" and vote.confirms(text))
    trace["gesture_confirmed"] = trace["player_choice_verified"] = approved
    return ChoiceReceipt(point, record) if approved else None


def align_action(req, read, review, decision, chosen, trace):
    """Only a unique, currently available, cited prop can drive a memory-based gesture."""
    if (trace.get("preference_request") in ("decline", "character", "recall")
            and not trace.get("player_choice_verified")
            and any(row.entry.category == "preference" for row in chosen)
            and (not decision.action or decision.action.type in ("point_at", "look_at"))):
        decision.action = None
        trace["action_check"] = "not_requested"
        return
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
