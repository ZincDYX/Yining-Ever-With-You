"""Bind each independently reviewed claim to its own source, never another owner's clause."""
import re
from dataclasses import dataclass

from .anchors import folded, locate
from .facts import owner_key
from .subjects import bound_to, possessive

_BOUNDARY = re.compile(r"[,，;；。！？!?\n]")
_PUNCTUATION = str.maketrans("，；：！？", ",;:!?")
# A comma may omit a repeated subject before a predicate. A noun phrase
# introducing a different person cannot establish that continuation.
_PREDICATE = re.compile(
    r"^(?:现在|如今|以后|往后|从此|后来|最近|一直|平时|今天|暂时)?"
    r"(?:也|还|就|才|更|最|只|会|常|都|改|换|是|叫|用|想|要|爱|喜欢|偏[好爱]|习惯)"
)


def _continuation(source, owner, literal):
    """Accept only an adjacent, explicitly cited subject and a dependent clause."""
    if not source or not owner or source.count(literal) != 1:
        return False
    for sentence in re.split(r"[;；。！？!?\n]", source):
        parts = [part.strip() for part in re.split("[,，]", sentence)]
        for left, right in zip(parts, parts[1:]):
            if left.strip("「」『』《》“”\"") == literal and bound_to(owner, right):
                return True
            if (owner == "我" and bound_to(owner, left) and literal in right
                    and _PREDICATE.match(folded(right)) and not re.search("[我你妳他她]", right)):
                return True
    return False


@dataclass(frozen=True)
class Support:
    owner: str
    verified: bool
    reason: str = ""
    citation: str = ""

    @property
    def conflict(self):
        return bool(self.reason)


def _source_span(proposed, text):
    """Recover a unique original span after width-only separator changes."""
    found = locate(proposed, text)
    if found or not proposed:
        return found
    haystack = folded(text).translate(_PUNCTUATION)
    needle = folded(proposed).translate(_PUNCTUATION)
    if not needle or len(haystack) != len(text) or len(needle) != len(proposed):
        return ""
    start = haystack.find(needle)
    if start < 0 or haystack.find(needle, start + 1) >= 0:
        return ""
    return text[start:start + len(needle)]


def source_units(text):
    """Address original player clauses, never a model-generated paraphrase."""
    units = (part.strip() for part in _BOUNDARY.split(text))
    return {f"u{i}": part for i, part in enumerate(s for s in units if s)}


def needs_sentence_proof(claims, text):
    """Select a review format, never a write. Require independent whole-source approval."""
    if (len(claims) != 1 or len(text) > 160 or re.search(r'[「」『』“”":：]', text)
            or len(source_units(text)) != 2):
        return False
    fact = claims[0]
    owner = locate(fact.subject, text)
    value = locate(fact.value, text)
    return bool(owner and value and _continuation(text, owner, value))


def _indexed(index, item, candidates, verdict, text):
    key = str(index)
    ref = verdict.citations[key]
    clause = source_units(text).get(ref)
    # Citations are local to the same turn and the same fact index.
    if not clause or verdict.whole_source or key in verdict.spans:
        return Support("", False, "invalid_citation")
    owner = locate(verdict.subjects.get(key, ""), clause)
    literal = locate(item.value, clause)
    if (not owner or len(owner) > 40 or folded(owner) != folded(item.subject)
            or not bound_to(owner, clause)):
        return Support("", False, "invalid_owner")
    if not literal or literal in owner or folded(clause).count(folded(literal)) != 1:
        return Support("", False, "literal_outside_span")
    # Do not let two people share a single unsegmented range or use a
    # short substring of another candidate's value as a separate fact.
    for i, other in enumerate(candidates):
        if i == index:
            continue
        if owner_key(other.subject) != owner_key(owner) and (
                verdict.citations.get(str(i)) == ref or locate(other.subject, clause)
                and other.subject not in owner):
            return Support("", False, "conflicting_owner")
        longer = locate(other.value, clause)
        if longer and literal != longer and literal in longer:
            return Support("", False, "overlapping_value")
    return Support(owner, True, citation=ref)


def direct_player_claim(index, claims, proofs, verdict, text):
    """A mixed utterance needs two separately grounded speakers' possessions."""
    proof = proofs[index]
    if (not proof.citation or not proof.verified or proof.owner != "我"
            or index not in verdict.direct or index not in verdict.approved):
        return False
    # No quoted or embedded first-person voice can override the turn role.
    clause = source_units(text)[proof.citation]
    if (not clause.startswith(proof.owner) or re.search(r'[「」『』“”":：]', text)
            or possessive(clause)):
        return False
    return any(i != index and p.verified and p.citation and p.citation != proof.citation
               and i in verdict.approved and p.owner != "我" and owner_key(claims[i].subject) == owner_key(p.owner)
               for i, p in enumerate(proofs))


def support(index, item, candidates, verdict, text):
    """An approval index alone cannot resolve conflicting or missing ownership."""
    key = str(index)
    if key in getattr(verdict, "citations", {}):
        return _indexed(index, item, candidates, verdict, text)
    owner = locate(verdict.subjects.get(key, ""), text)
    source = _source_span(verdict.spans.get(key, ""), text)
    proposed = locate(item.subject, text)
    literal = locate(item.value, text)
    if not literal:
        return Support(owner, False, "missing_literal")
    if verdict.spans.get(key) and not source:
        return Support(owner, False, "invalid_span")
    if source and literal not in source:
        return Support(owner, False, "literal_outside_span")
    if owner and (len(owner) > 40 or literal in owner):
        return Support("", False, "invalid_owner")
    subject = owner or proposed
    # If the same value occurs several times, a different clause cannot
    # invalidate an explicit pairing in this one.
    others = {locate(c.subject, text) for c in candidates if owner_key(c.subject) != owner_key(subject)}
    others.update(locate(v, text) for k, v in verdict.subjects.items()
                  if k != key and owner_key(v) != owner_key(subject))
    others.discard("")
    parts = [c for c in _BOUNDARY.split(text) if literal in c]

    def local(c, s):
        return s and s in c and not (s == "我" and possessive(c))

    if owner and source and owner not in source:
        # A short citation may quote the value only. Repeated subjects or
        # sibling properties are safe only with a unique, local pairing.
        single = text.count(owner) == 1 and len(candidates) == 1
        paired = (text.count(literal) == 1 and not others and len(parts) == 1
                  and local(parts[0], owner) and source in parts[0])
        if owner != proposed or not (single or paired):
            return Support(owner, False, "owner_outside_span")
        if paired:
            source = parts[0]

    # One candidate may omit a second person entirely. Apply the local
    # evidence constraint to the player just as to a named owner.
    if subject and not any(local(c, subject) for c in parts):
        # A short verbatim citation can omit its antecedent. Examine only
        # the adjacent clauses of this utterance, never previous dialogue.
        context = text if source and owner and owner not in source else source
        if others or len(candidates) != 1 or owner != proposed or not _continuation(context, owner, literal):
            return Support(owner, False, "owner_outside_clause")
    # A verbatim clause verified independently may supply the literal owner even
    # when the reviewer did not duplicate its text in the subjects map.
    if not owner and source and local(source, proposed) and not any(
            local(source, x) and x not in proposed and x not in literal for x in others):
        owner = proposed
    verified = bool(owner and (not source or local(source, owner)))
    return Support(owner, verified)
