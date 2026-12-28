"""Independent, optional corroboration of a dependent event clause."""
import re
from dataclasses import dataclass, replace
from typing import Annotated

from pydantic import BeforeValidator

from .anchors import folded, locate
from .subjects import bound_to


CONTINUATION_PROMPT = """
同一件本人已經發生的生活經歷分成兩句時，另填 continuations，格式為 [[主分句的u編號,補充分句的u編號,"我"]]。
僅限前句明寫「我」，緊接逗號後省略相同的主語，後句只補充同一件事的經過、結果或具體細節。兩句都要能原樣保存。若有第二人、其他主詞或獨立資訊、引語、關係事件、提議、疑問、條件或不確定，省略此欄。
若需填 disclosures，同一經歷只列主分句，必填 continuations。若需核准事實，分別核對每個值，值在主句或跨逗號就以主句為 citations，值只在後句才以後句為 citations、主句為 antecedents。仍須核准主人及 direct。
"""

REPORT_SCOPE = """
獨立判斷兩個 value 是否逐字出現在同一次、已發生的本人經歷中。以 source_units 的原文順序為準，properties 的順序與分句順序無關。
必須是前句明寫當事人，緊接的後句省略同一主語、只補充同一事件的成果或細節。分別核對兩個值，兩句原話全部都可保存才同意。
same_player 為 true 表示主句的「我」指玩家本人，且補充句的行為者仍是玩家。lead 和 detail 只能填 source_units 中的編號，不複述句子。
同意時只輸出 {"approved":[0,1],"lead":"主句的u編號","detail":"補充句的u編號","same_player":true}。approved 用 properties 索引。
換主語、不同事件、獨立屬性、關係事件、引語、否定、假設、未完成、私密資訊或不確定，一律輸出 {"approved":[],"same_player":false}。
"""


def _optional(value):
    # A malformed optional vote cannot invalidate an otherwise useful reading.
    if not isinstance(value, (list, tuple)) or len(value) != 1:
        return ()
    row = value[0]
    if not isinstance(row, (list, tuple)) or len(row) != 3 or row[2] != "我":
        return ()
    # Some providers emit wire indices as JSON integers. Never treat a
    # boolean, an unprefixed numeric string or a float as a citation.
    refs = tuple(f"u{ref}" if type(ref) is int else ref for ref in row[:2])
    if not all(isinstance(ref, str) and re.fullmatch(r"u[0-9]{1,3}", ref) for ref in refs):
        return ()
    return ((*refs, row[2]),) if int(refs[1][1:]) == int(refs[0][1:]) + 1 else ()


Continuations = Annotated[tuple[tuple[str, str, str], ...], BeforeValidator(_optional)]


@dataclass(frozen=True)
class ReportEvidence:
    """Created from grounded source units, never deserialized from a model response."""
    excerpts: tuple[str, ...]
    links: tuple[tuple[str, str, str], ...] = ()
    proposed: bool = False

    def covers(self, raw, first, second, vote):
        if not raw or (self.links and self.links != vote):
            return False
        return self.excerpts == (raw,) if len(self.excerpts) == 1 else self.excerpts == (first, second)


def corroborate(verdict, source):
    vote = getattr(verdict, "continuations", ())
    if (not vote or not source
            or source.owner not in ("player", "unclear") or source.questions
            or source.presentation != "unspecified"):
        return verdict
    evidence = getattr(source, "_report", None)
    if (not evidence or tuple(source.disclosures) != evidence.excerpts
            or evidence.links and vote != evidence.links):
        return verdict
    checked = verdict.model_copy()
    checked._report = evidence
    return checked


def original_pair(units, vote, text):
    """Recover exactly the two indicated units, including the original comma."""
    if not vote:
        return ""
    first, second, owner = vote[0]
    lead, tail = units.get(first, ""), units.get(second, "")
    if (not lead or not tail or lead.count(owner) != 1 or owner in tail
            or text.count(lead) != 1 or text.count(tail) != 1 or len(tail) > 64):
        return ""
    start = text.index(lead)
    end = text.index(tail) + len(tail)
    gap = text[start + len(lead):end - len(tail)]
    if not re.fullmatch(r"[ \t]*[,，][ \t]*", gap):
        return ""
    raw = text[start:end]
    return raw if len(raw) <= 120 and not re.search(r"""[「」『』“”‘’"':：?？]""", raw) else ""


def corroborated_excerpt(index, item, claims, verdict, units, text):
    """Never upgrade a proposal, fact, conflicting claim or unrelated observation."""
    vote = getattr(verdict, "continuations", ())
    key = str(index)
    evidence = getattr(verdict, "_report", None)
    if (not evidence or not vote or len(claims) != 1 or item.domain != "experience"
            or item.subject != "我" or verdict.event != "none" or not verdict.coverage
            or verdict.approved != [index] or verdict.direct != [index]
            or verdict.subjects != {key: item.subject} or verdict.temporary or verdict.omission):
        return ""
    first, second, _ = vote[0]
    raw = original_pair(units, vote, text)
    if not raw or not evidence.covers(raw, units[first], units[second], vote):
        return ""
    literal = locate(item.value, raw)
    if not literal or folded(text).count(folded(literal)) != 1:
        return ""
    if len(evidence.excerpts) == 2:
        # A full-span proposal already quotes both clauses. It can be
        # preserved when the source reader independently located both and
        # the reviewer approved that exact event and speaker. A topic from
        # one clause alone cannot borrow the other clause on this path.
        left, right = evidence.excerpts
        if (item.operation != "add" or item.previous or verdict.retractions
                or literal in left or literal in right or not literal.endswith(right)
                or raw.index(literal) > len(left) - 2):
            return ""
    if literal in units[second]:
        # Two explicit, identical links already name the antecedent. A
        # conflicting reference still vetoes the entire quotation.
        agreed = not verdict.antecedents and evidence.links == vote
        if verdict.citations != {key: second} or not (agreed or verdict.antecedents == {key: first}):
            return ""
    elif verdict.citations != {key: first} or verdict.antecedents:
        return ""
    return raw


@dataclass(frozen=True)
class ReportFragment:
    """Identity of a proposed player disclosure within one immutable input.

    Claim indices and generated search labels can change on a second read.
    Only the cited unit and its unique literal can identify that same detail.
    """
    unit: str
    literal: str

    @classmethod
    def resolve(cls, claim, unit, units, text, *, detail=False):
        domain = claim.domain == "experience" or (detail and claim.domain == "attribute")
        if (claim.subject != "我" or not domain or claim.operation != "add"
                or claim.previous or not claim.attribute or not 2 <= len(claim.value) <= 24):
            return None
        literal = locate(claim.value, units.get(unit, ""))
        if literal and folded(text).count(folded(literal)) == 1:
            return cls(unit, literal)


def pending_report(source, read, units, text):
    """Request a separate ownership check, without granting either clause."""
    evidence = getattr(source, "_pending_report", None)
    # A fully identified speaker with two extracted fragments already has
    # a per-fragment check. Only an incomplete projection needs another vote.
    if len(read.facts) == 2:
        ready = getattr(source, "_report", None)
        # Already bound event fragments use their existing joint proof.
        # A tentative pair needs an additional vote only to distinguish a
        # result recorded as an attribute from a separate mutable property.
        if (getattr(source, "owner", "") == "player" or ready and ready.links
                or evidence and evidence.proposed and all(c.domain == "experience" for c in read.facts)):
            return None
    if (not evidence or read.who != "self" or read.event != "none" or read.recall
            or read.action != "none" or read.confidence < .88 or len(read.facts) not in (1, 2)
            or tuple(source.disclosures) != evidence.excerpts):
        return None
    first, second, owner = evidence.links[0]
    raw = original_pair(units, evidence.links, text)
    if not raw or not bound_to(owner, units[first]) or evidence.excerpts != (units[first], units[second]):
        return None
    # A topic may be one word or span the original comma. Judge the two
    # complete units in either case, without inventing another boundary.
    if len(read.facts) == 1:
        if evidence.proposed:
            return None
        return evidence if ReportFragment.resolve(read.facts[0], first, {first: raw}, text) else None
    refs = {part.unit for claim in read.facts for ref in (first, second)
            if (part := ReportFragment.resolve(claim, ref, units, text, detail=ref == second))}
    return evidence if len(refs) == len(read.facts) else None


def report_properties(evidence, claims):
    if len(claims) == 1:
        # Supply two literal units without any inferred owner or summary.
        # A reviewer may not fill in missing narrative or swap their order.
        return {str(i): dict(domain="experience", value=part) for i, part in enumerate(evidence.excerpts)}
    return {str(i): dict(domain=c.domain, value=c.value) for i, c in enumerate(claims)}


def _locate_topic(verdict, claims, units, text):
    """Resolve a head citation only inside an independently bound occurrence."""
    lead, tail, _ = verdict.continuations[0]
    if (verdict.citations == {"0": lead} and not verdict.antecedents
            and ReportFragment.resolve(claims[0], tail, units, text)):
        verdict = verdict.model_copy(update=dict(citations={"0": tail}, antecedents={"0": lead}))
    if corroborated_excerpt(0, claims[0], claims, verdict, units, text):
        return verdict


def confirm_report(evidence, verdict, review, claims, units, text):
    """Require the same occurrence in all three votes, never repair a dissent."""
    if not evidence.links:
        return verdict
    # The program grounds both literals against their unique units. The
    # independent reader judges the shared subject once, over the entire pair.
    # Explicit legacy citations remain binding, including a wrong antecedent.
    if review.model_fields_set == {"rows"} and len(review.rows) == 2:
        rows = review.rows
    elif (review.model_fields_set == {"approved", "lead", "detail", "same_player"}
          and sorted(review.approved) == [0, 1] and review.same_player
          and ((review.lead, review.detail, "我"),) == evidence.links):
        rows = None
    else:
        return verdict
    lead, tail, owner = evidence.links[0]
    if evidence.proposed and (rows is not None or verdict.continuations != evidence.links):
        return verdict
    if verdict.continuations != evidence.links:
        if rows is not None or "continuations" in verdict.model_fields_set:
            return verdict
        # When the primary value reviewer did not vote on the relationship
        # between clauses, the two independent scope votes must agree. Explicit
        # rejections, missing approvals and wrong citations still veto the write.
        candidate = verdict.model_copy(update={"continuations": evidence.links})
    else:
        candidate = verdict.model_copy()
    candidate._report = evidence
    if rows is None and verdict._ranges:
        # Split a range into value and owner coordinates only within the exact
        # approved occurrence. A citation of the wrong pair is never repaired.
        citations = dict(candidate.citations)
        for key, span in verdict._ranges.items():
            if span != (lead, tail) or key not in {str(i) for i in range(len(claims))}:
                return verdict
            matches = [ref for ref in span if ReportFragment.resolve(claims[int(key)], ref, units, text)]
            if len(matches) != 1 or citations.get(key) != "":
                return verdict
            citations[key] = matches[0]
        candidate = candidate.model_copy(update={"citations": citations})
    if len(claims) == 1:
        expected = {(0, owner, lead, lead, True), (1, owner, tail, lead, True)}
        if (rows is not None and set(rows) != expected) or verdict.retractions or verdict.whole_source or verdict.spans:
            return verdict
        # Only after both complete units are independently bound can a
        # single topic cite this occurrence as a single verbatim passage.
        raw = original_pair(units, evidence.links, text)
        candidate._report = ReportEvidence((raw,), evidence.links)
        return _locate_topic(candidate, claims, units, text) or verdict
    if not coalesced_report(claims, candidate, units, text, None):
        return verdict
    expected = {(i, owner, candidate.citations[str(i)], lead, True) for i in range(len(claims))}
    return candidate if rows is None or set(rows) == expected else verdict


def reconcile_reports(read, initial, revised, checked, rows, units, text):
    """Reindex complementary approvals for the same player-reported occurrence.

    The initial reviewer must have certified the link and the speaker. The
    independent source reader must have identified both clauses. The second
    pass can fill a gap but cannot change a literal, assign an owner, or
    promote a claim on the strength of a disclosure alone.
    """
    evidence = getattr(initial, "_report", None)
    if (not evidence or not initial.continuations or not initial.coverage or initial.omission
            or initial.event != "none" or initial.spans or initial.whole_source
            or initial.retractions or initial.temporary or not rows
            or len(read.facts) != 1 or len(revised.facts) not in (1, 2)
            or (read.day, read.period) != (revised.day, revised.period)
            or any(r.who != "self" or r.event != "none" or r.recall or r.confidence < .88
                   or r.action != "none" for r in (read, revised))):
        return checked
    lead, tail, owner = initial.continuations[0]
    raw = original_pair(units, initial.continuations, text)
    if (not raw or not evidence.covers(raw, units[lead], units[tail], initial.continuations)
            or not bound_to(owner, units[lead]) or re.search(r"[你妳他她]", raw)):
        return checked
    ref = initial.citations.get("0")
    if (initial.approved != [0] or initial.direct != [0] or initial.subjects != {"0": owner}
            or len(initial.citations) != 1 or ref not in (lead, tail)
            or initial.antecedents and (ref != tail or initial.antecedents != {"0": lead})):
        return checked
    if len(revised.facts) == 1:
        # The source reader already bound the entire quotation. A blind
        # recheck must locate the unchanged literal and its owner separately.
        if (evidence.links == initial.continuations and evidence.excerpts == (raw,)
                and ref == lead and read.facts == revised.facts
                and rows == [(0, owner, tail, lead, True)]
                and ReportFragment.resolve(read.facts[0], tail, units, text)):
            return _locate_topic(initial, read.facts, units, text) or checked
        return checked
    previous = ReportFragment.resolve(read.facts[0], ref, units, text)
    if not previous:
        return checked

    fragments = {}
    for i, claim in enumerate(revised.facts):
        for unit in (lead, tail):
            part = ReportFragment.resolve(claim, unit, units, text)
            if part:
                fragments[i] = part
    if {p.unit for p in fragments.values()} != {lead, tail} or previous not in fragments.values():
        return checked
    # The binding parser discards invalid rows. Inspect the original votes
    # too, so a conflicting owner or citation can never look like abstention.
    approved = {previous}
    if len({row[0] for row in rows}) != len(rows):
        return checked
    for index, subject, unit, origin, direct in rows:
        if (index not in fragments or unit != fragments[index].unit or subject != owner
                or origin != lead or not direct or (unit == lead and index not in checked.approved)):
            return checked
        # An omitted subject requires explicit ownership on this pass and
        # the other reviewer's independent same-event link above.
        approved.add(fragments[index])
    if approved != set(fragments.values()):
        return checked
    citations = {str(i): part.unit for i, part in fragments.items()}
    combined = checked.model_copy(update=dict(
        approved=list(fragments), direct=list(fragments), subjects={key: owner for key in citations},
        citations=citations, antecedents={key: lead for key, unit in citations.items() if unit == tail},
        continuations=initial.continuations))
    combined._report = evidence
    return combined


def extend_report(before, after, statuses):
    """A longer approved quote can improve coverage without changing row count."""
    if len(before) != 1 or len(after) != 1 or sorted(statuses) != ["confirmed", "merged"]:
        return None
    original, updated = before[0], after[0]
    if (not original.excerpt or len(original.excerpt) >= len(updated.excerpt)
            or not updated.excerpt.startswith(original.excerpt)
            or replace(updated, attribute=original.attribute, excerpt=original.excerpt) != original):
        return None
    return replace(original, excerpt=updated.excerpt)


def coalesced_report(claims, verdict, units, text, rejections):
    """Two direct additions may describe one event, never two mutable properties.

    The source reader must independently identify both disclosures or the
    exact pair. The reviewer additionally confirms one occurrence, each
    owner, each literal and its own source. Order is determined by citations.
    """
    vote = getattr(verdict, "continuations", ())
    evidence = getattr(verdict, "_report", None)
    if (not evidence or not vote or len(claims) != 2
            or verdict.event != "none" or not verdict.coverage or verdict.omission
            or verdict.temporary or verdict.retractions or verdict.whole_source or verdict.spans
            or sorted(verdict.approved) != [0, 1] or sorted(verdict.direct) != [0, 1]
            or verdict.subjects != {"0": "我", "1": "我"} or len(verdict.citations) != 2):
        return None
    first, second, _ = vote[0]
    raw = original_pair(units, vote, text)
    if not raw or set(verdict.citations.values()) != {first, second}:
        return None
    if not evidence.covers(raw, units[first], units[second], vote):
        return None
    for i, claim in enumerate(claims):
        ref = verdict.citations.get(str(i))
        # A producer may label a completed event's result as an attribute.
        # Only two explicit votes can keep that fragment in the original
        # quote. It never becomes a separate, editable property.
        detail = (ref == second and claim.domain == "attribute" and evidence.links == vote
                  and (rejections is None or rejections.get(str(i)) == "invalid_owner"))
        if (claim.subject != "我" or (claim.domain != "experience" and not detail) or claim.operation != "add"
                or claim.previous or not 2 <= len(claim.value) <= 24 or not claim.attribute
                or ref not in units or not locate(claim.value, units[ref])
                or folded(text).count(folded(claim.value)) != 1):
            return None
    head = 0 if verdict.citations["0"] == first else 1
    if verdict.antecedents and verdict.antecedents != {str(1 - head): first}:
        return None
    return head, raw
