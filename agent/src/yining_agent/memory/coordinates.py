"""Pass a tentative reading to a later verifier without copying any words.

Only clause numbers, offsets into the original clause and a closed domain
index may cross the handoff. A coordinate is never a grant or a memory.
"""
from typing import Literal, NamedTuple

from pydantic import Field

from ..contracts import Data
from .anchors import PREFERENCE_LABELS, locate
from .subjects import bound_to


_DOMAINS = ("attribute", "experience", "drink", "music", "book")


class Coordinates(NamedTuple):
    clause: int
    domain: int
    owner_start: int
    owner_end: int
    value_start: int
    value_end: int
    key_start: int
    key_end: int

    def resolve(self, eligible):
        """Rebuild an untrusted candidate only inside the live lease's scope."""
        unit = f"u{self.clause}"
        text = eligible.get(unit, "")
        if not text or not 0 <= self.domain < len(_DOMAINS):
            return None
        domain = _DOMAINS[self.domain]
        key = PREFERENCE_LABELS.get(domain) or text[self.key_start:self.key_end]
        candidate = Suggestion(domain=domain, subject=text[self.owner_start:self.owner_end],
                               attribute=key, value=text[self.value_start:self.value_end])
        # No negative indexing, out-of-range truncation, ambiguous quotation,
        # or alteration of a canonical domain key, even on a corrupt checkpoint.
        if candidate.bind(self.clause, text) != self:
            return None
        return dict(units=[unit], **candidate.model_dump())


class Suggestion(Data):
    domain: Literal["attribute", "experience", "drink", "music", "book"]
    subject: str = Field(max_length=40)
    attribute: str = Field(max_length=40)
    value: str = Field(max_length=96)

    def bind(self, index, text):
        subject = locate(self.subject, text)
        owner = bound_to(subject, text)
        value = locate(self.value, text)
        if not owner or not value or text.count(value) != 1 or value in subject:
            return None
        start = text.index(value)
        if start < owner[1] and owner[0] < start + len(value):
            return None
        if self.domain in PREFERENCE_LABELS:
            key_start = key_end = 0
        else:
            key = locate(self.attribute, text)
            if not key or text.count(key) != 1:
                return None
            key_start = text.index(key)
            key_end = key_start + len(key)
        return Coordinates(index, _DOMAINS.index(self.domain), *owner, start, start + len(value),
                           key_start, key_end)


def resolve_all(rows, eligible):
    """Partial or stale coordinates always fall back to a fresh extraction."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= 6:
        return []
    candidates = []
    try:
        for row in rows:
            if (not isinstance(row, list) or len(row) != len(Coordinates._fields)
                    or any(type(n) is not int or n < 0 for n in row)):
                return []
            candidate = Coordinates(*row).resolve(eligible)
            if not candidate:
                return []
            candidates.append(candidate)
    except ValueError:
        return []
    return candidates if len({item["units"][0] for item in candidates}) == len(rows) else []
