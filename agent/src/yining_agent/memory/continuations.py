"""Independent, optional corroboration of a dependent event clause."""
import re
from dataclasses import dataclass
from typing import Annotated

from pydantic import BeforeValidator

from .anchors import folded, locate


CONTINUATION_PROMPT = """
同一件本人已經發生的生活經歷分成兩句時，另填 continuations，格式為 [[主分句的u編號,補充分句的u編號,"我"]]。
僅限前句明寫「我」，緊接逗號後省略相同的主語，後句只補充同一件事的經過、結果或具體細節。兩句都要能原樣保存。若有第二人、其他主詞或獨立資訊、引語、關係事件、提議、疑問、條件或不確定，省略此欄。
若需填 disclosures，只列主分句。若需核准事實，值在主句或跨逗號就以主句為 citations，值只在後句才以後句為 citations、主句為 antecedents。仍須核准主人及 direct。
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
        if verdict.citations != {key: second} or verdict.antecedents != {key: first}:
            return ""
    elif verdict.citations != {key: first} or verdict.antecedents:
        return ""
    return raw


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
                  and rejections.get(str(i)) == "invalid_owner")
        if (claim.subject != "我" or (claim.domain != "experience" and not detail) or claim.operation != "add"
                or claim.previous or not 2 <= len(claim.value) <= 24 or not claim.attribute
                or ref not in units or not locate(claim.value, units[ref])
                or folded(text).count(folded(claim.value)) != 1):
            return None
    head = 0 if verdict.citations["0"] == first else 1
    if verdict.antecedents and verdict.antecedents != {str(1 - head): first}:
        return None
    return head, raw
