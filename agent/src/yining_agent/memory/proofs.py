"""Bind each independently reviewed claim to its own source, never another owner's clause."""
import re
from dataclasses import dataclass

from .anchors import locate
from .facts import owner_key
from .subjects import possessive

_BOUNDARY = re.compile(r"[,，;；。！？!?\n]")


@dataclass(frozen=True)
class Support:
    owner: str
    verified: bool
    conflict: bool


def support(index, item, candidates, verdict, text):
    """An approval index alone cannot resolve conflicting or missing ownership."""
    key = str(index)
    owner = locate(verdict.subjects.get(key, ""), text)
    source = locate(verdict.spans.get(key, ""), text)
    proposed = locate(item.subject, text)
    literal = locate(item.value, text)
    if not literal:
        return Support(owner, False, True)
    if verdict.spans.get(key) and (not source or literal not in source):
        return Support(owner, False, True)
    if owner and source and owner not in source:
        if owner != proposed or text.count(owner) != 1 or len(candidates) != 1:
            return Support(owner, False, True)
    if owner and (len(owner) > 40 or literal in owner):
        return Support("", False, True)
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

    # An omitted sibling cannot make a whole-utterance quote proof of
    # ownership. Named subjects need an explicit local pairing.
    if subject and subject != "我" and not any(local(c, subject) for c in parts):
        return Support(owner, False, True)
    if parts and not any(local(c, subject) for c in parts) and all(
            any(local(c, other) and other not in literal for other in others) for c in parts):
        return Support(owner, False, True)
    # A verbatim clause verified independently may supply the literal owner even
    # when the reviewer did not duplicate its text in the subjects map.
    if not owner and source and local(source, proposed) and not any(
            local(source, x) and x not in proposed and x not in literal for x in others):
        owner = proposed
    verified = bool(owner and (not source or local(source, owner)))
    return Support(owner, verified, False)
