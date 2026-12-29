"""Bind each independently reviewed claim to its own source, never another owner's clause."""
import re
from dataclasses import dataclass

from .anchors import folded, locate
from .continuations import corroborated_excerpt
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
            if (owner == "我" and literal in right
                    and _adjacent_owner({"u0": left, "u1": right}, "u0", "u1", owner, source)):
                return True
    return False


@dataclass(frozen=True)
class Support:
    owner: str
    verified: bool
    reason: str = ""
    citation: str = ""
    excerpt: str = ""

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


def covered_additions(claims, text, verdict):
    """Can the independent input review account for every source unit by itself?

    This is a scheduling decision, never a grant. Do not derive owner labels,
    citations, actions or approvals from the draft or its speech review.
    """
    if (not verdict.coverage or verdict.omission or verdict.event != "none" or verdict.parent
            or verdict.action or verdict.room_question or verdict.preference_request != "unknown"
            or verdict.antecedents or verdict.continuations or verdict.temporary or verdict.retractions
            or verdict.whole_source or verdict.spans or verdict._ranges
            or sorted(verdict.approved) != list(range(len(claims)))):
        return False
    for index, item in enumerate(claims):
        checked = support(index, item, claims, verdict, text)
        if (not checked.verified or checked.conflict or checked.citation != f"u{index}"
                or checked.owner != item.subject or (item.subject == "我") != (index in verdict.direct)):
            return False
    return True


def keep_confirmed(before, after, first, second, statuses, units):
    """Keep the first binding when a second pass relabels a sibling disclosure.

    Only independently approved additions in distinct, self-contained clauses
    qualify. The new review must locate every prior owner and literal again.
    A changed topic or domain therefore has no authority to rewrite a row.
    """
    if (not before or len(after) <= len(before) or not first or not second.coverage
            or any(v.event != "none" or v.antecedents or v.retractions or v.temporary
                   or v.whole_source or v.spans for v in (first, second))
            or any(f.operation != "add" or f.previous or f.proposal for f in (*before, *after))):
        return after
    indices = [i for i, state in enumerate(statuses) if state == "confirmed"]
    if len(indices) != len(before) or sorted(second.approved) != list(range(len(after))):
        return after

    def citation(vote, index, fact):
        key = str(index)
        ref = vote.citations.get(key)
        clause = units.get(ref, "")
        if (index not in vote.approved or vote.subjects.get(key) != fact.subject
                or fact.subject == "我" and index not in vote.direct
                or not bound_to(fact.subject, clause) or not locate(fact.literal, clause)
                or fact.excerpt and fact.excerpt != clause):
            return None
        return ref

    original = {citation(first, i, f): f for i, f in zip(indices, before, strict=True)}
    refs = [citation(second, i, f) for i, f in enumerate(after)]
    if (None in refs or len(set(refs)) != len(after) or len(original) != len(before)
            or not original.keys() <= set(refs)):
        return after
    kept = tuple(original.get(ref, fact) for ref, fact in zip(refs, after, strict=True))
    if any((old.subject, old.literal) != (new.subject, new.literal)
           for old, new in zip(kept, after, strict=True)):
        return after
    keys = {(owner_key(f.subject), f.category or f.note_domain or f.excerpt or folded(f.attribute)) for f in kept}
    return kept if len(keys) == len(kept) else after


def outside_event(part, event_quote):
    """A shorter quotation reserves its containing source unit and vice versa."""
    if not event_quote:
        return True
    part = folded(part.strip())
    units = source_units(folded(event_quote))
    return bool(part and units) and all(part not in unit and unit not in part for unit in units.values())


def experience_excerpt(index, claims, proof, verdict, text):
    """Only preserve a self-contained, independently cited report.

    A reviewer can authorize a property across clauses with an antecedent.
    That would make a stored excerpt ambiguous without storing extra speech.
    A second fact in the same clause could also survive deletion of its row.
    """
    ref = proof.citation
    if (not proof.verified or not ref or str(index) in verdict.antecedents and not proof.excerpt
            or index not in verdict.approved or (proof.owner == "我" and index not in verdict.direct)):
        return ""
    clause = proof.excerpt or source_units(text).get(ref, "")
    if not clause or len(clause) > 120 or text.count(clause) != 1:
        return ""
    if any(i != index and (verdict.citations.get(str(i)) == ref or locate(other.value, clause))
           for i, other in enumerate(claims)):
        return ""
    return clause


def needs_sentence_proof(claims, text):
    """Select a review format, never a write. Require independent whole-source approval."""
    if (len(claims) != 1 or len(text) > 160 or re.search(r'[「」『』“”":：]', text)
            or len(source_units(text)) != 2):
        return False
    fact = claims[0]
    owner = locate(fact.subject, text)
    value = locate(fact.value, text)
    return bool(owner and value and _continuation(text, owner, value))


def _adjacent_owner(units, prior, ref, owner, text):
    """Validate a reviewer-supplied antecedent. Never infer one by proximity."""
    left, right = units.get(prior), units[ref]
    if not left or int(ref[1:]) != int(prior[1:]) + 1:
        return False
    # Numbered units omit punctuation. A sentence break, quote or repeated
    # fragment would make a plausible but unrelated pairing possible.
    if text.count(left) != 1 or text.count(right) != 1 or not re.search(
            re.escape(left) + r"[ \t]*[,，][ \t]*" + re.escape(right), text):
        return False
    if re.search(r"""[「」『』“”‘’"':：?？]""", text):
        return False
    subject = locate(owner, left)
    if not subject or not bound_to(subject, left) or locate(subject, right):
        return False
    rest = folded(left.replace(subject, "", 1) + "，" + right)
    if re.search(r"我|你|妳|他|她|不|没|未|别|并非|无|说|转述|假如|如果|假设|要是|或许|可能", rest):
        return False
    # A subjectless predicate or fronted prepositional phrase can continue
    # the previous clause. A new noun phrase cannot borrow its owner's ID.
    clause = folded(right)
    adjunct = re.match(r"^(?:也|还|又|再)?(?:给|为|把|将|用|在|从|往|向|对|拿|以)", clause)
    if adjunct and possessive("我" + clause[adjunct.end():]):
        return False
    return bool(adjunct or _PREDICATE.match(clause))


def _indexed(index, item, candidates, verdict, text):
    key = str(index)
    ref = verdict.citations[key]
    units = source_units(text)
    clause = units.get(ref)
    # Citations are local to the same turn and the same fact index.
    if not clause or verdict.whole_source or key in verdict.spans:
        return Support("", False, "invalid_citation")
    if item.domain == "proposal":
        # The speaker of a direct invitation is the player, including when
        # an explicit pronoun is omitted. Never infer this from the topic.
        literal = locate(item.value, clause)
        if (item.subject == verdict.subjects.get(key) == "我" and index in verdict.direct
                and index in verdict.approved and key not in verdict.antecedents and literal
                and folded(clause).count(folded(literal)) == 1):
            return Support("我", True, citation=ref)
        return Support("", False, "unconfirmed_invitation")
    owner_clause = clause
    joint = corroborated_excerpt(index, item, candidates, verdict, units, text)
    if joint:
        owner_clause = units[verdict.continuations[0][0]]
        clause = joint
    elif key in getattr(verdict, "antecedents", {}):
        prior = verdict.antecedents[key]
        if (index not in verdict.approved or not verdict.coverage
                or item.subject == "我" and index not in verdict.direct
                or any(owner_key(c.subject) != owner_key(item.subject) for c in candidates)
                or not _adjacent_owner(units, prior, ref, item.subject, text)):
            return Support("", False, "ambiguous_antecedent")
        owner_clause = units[prior]
        if folded(text).count(folded(item.value)) != 1:
            return Support("", False, "ambiguous_literal")
    owner = locate(verdict.subjects.get(key, ""), owner_clause)
    literal = locate(item.value, clause)
    if (not owner or len(owner) > 40 or folded(owner) != folded(item.subject)
            or not bound_to(owner, owner_clause)):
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
    return Support(owner, True, citation=ref, excerpt=joint)


def split_claims(claims, text):
    """Select cross-clause ambiguities for review, never for storage."""
    if not claims or len({c.subject for c in claims}) != 1:
        return {}
    units = source_units(text)
    # An utterance can describe an object in a first clause but yield only
    # one durable property. Its subject still needs the same evidence.
    if all(c.domain == "experience" for c in claims):
        # Independent concurrent votes are required. A generic property
        # antecedent retry cannot authorize a narrative quotation.
        return {}
    if len(claims) == 1:
        fact = claims[0]
        if not any(locate(fact.value, units[k]) and _adjacent_owner(units, prev, k, fact.subject, text)
                   for prev, k in zip(units, list(units)[1:])):
            return {}
    return {str(i): claim.value for i, claim in enumerate(claims) if claim.operation == "add"
            and any(locate(claim.value, part) and not locate(claim.subject, part)
                    for part in units.values())}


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
    if key in getattr(verdict, "antecedents", {}):
        return Support("", False, "invalid_citation")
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
