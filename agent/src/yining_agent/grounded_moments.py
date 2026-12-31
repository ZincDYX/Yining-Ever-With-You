"""Bind independently reviewed relationship events to the player's words."""

from collections import Counter
import re

from .grounded_facts import _asserted_span
from .memory.anchors import folded, locate
from .memory.proofs import source_units
from .memory.subjects import possessive


_SENTENCE = re.compile(r"[^。！？.!?\n]+[。！？.!?]?")
_TRANSITION = re.compile(r"但是|而是|反而|随后|隨後|然后|然後|接着|接著|却|卻|但|就|便")
# A negated relative clause can describe an object of an affirmative
# predicate. Only offer the split for an explicit first-person construction
# and a separate completed predicate. Never strip an initial denial.
_MODIFIED_OBJECT = re.compile(
    r"我(?:把|将|將|拿|用)[^没沒未不]*[没沒未不][^的了没沒未不]+的"
    r"(?=[^你妳他她我没沒未不]{2,}了[^没沒未不]*$)"
)


def action_parts(unit: str) -> dict[str, str]:
    """Offer verbatim alternatives for a mixed-polarity clause, never select one.

    A connector can also occur inside a word. An incomplete fragment or a
    change of subject must be rejected by the independent reader. Keep the
    original unit intact on ambiguous segmentation.
    """
    if not re.search(r"[没沒未不]", unit):
        return {}
    modifier = _MODIFIED_OBJECT.match(unit)
    if modifier:
        return dict(first=modifier.group(), second=unit[modifier.end():])
    parts = _TRANSITION.split(unit)
    if len(parts) != 2 or any(len(p.strip()) < 2 for p in parts):
        return {}
    return dict(first=parts[0], second=parts[1])


def statements(text: str) -> dict[str, str]:
    """Use whole statements for semantic decisions. Do not splice separate clauses."""
    return {f"s{i}": m.group().strip() for i, m in enumerate(_SENTENCE.finditer(text))
            if any(c.isalnum() for c in m.group())}


def linked_statement(text: str, proposed: str, selected: str) -> str:
    """The independent review names one complete assertion in the player's own words."""
    if not isinstance(proposed, str) or not selected:
        return ""
    proposal = locate(proposed.strip(), text)
    if proposal != text:
        if proposal not in source_units(selected).values() or folded(text).count(folded(proposal)) != 1:
            return ""
    if (selected not in statements(text).values() or folded(text).count(folded(selected)) != 1
            or not _asserted_span(selected, 0, len(selected))):
        return ""
    counts = Counter(map(folded, source_units(text).values()))
    if any(counts[folded(unit)] != 1 for unit in source_units(selected).values()):
        return ""
    return selected


def incident_scope(text: str, proposed: str, target: str) -> tuple[str, str]:
    """Choose a complete sentence around one attested action, with optional previous context."""
    quote = locate(proposed.strip(), text)
    # A clause index is a hint. The action itself must match exactly one unit
    # in the full testimony, including under simplified/traditional folding.
    action = locate(target.strip(), text)
    if (not quote or not action or folded(text).count(folded(action)) != 1
            or (quote != text and quote not in source_units(text).values())
            or not any(action in unit for unit in source_units(text).values())):
        return "", ""
    sentences = list(_SENTENCE.finditer(text))
    for i, sentence in enumerate(sentences):
        if action not in sentence.group():
            continue
        claim = sentence.group().strip()
        extended = text[sentences[i - 1].start():sentence.end()].strip() if i else ""
        if (len(extended) > 96 or any(c in extended for c in "？?\n")
                or any(c in extended for c in '「」『』“”"')):
            extended = ""
        return claim, extended
    return "", ""


def disclosure_source(text: str, quote: str, target: str) -> bool:
    """Check provenance only. The independent reading decides what actually happened.

    The source is intact testimony around the action. A shorter action span
    identifies the conduct within it, but never replaces it in storage.
    """
    sentence, extended = incident_scope(text, text, target)
    if not sentence or (quote not in (text, sentence, extended) and quote not in source_units(text).values()):
        return False
    action = locate(target.strip(), quote)
    if not action or quote.count(action) != 1 or not any(c.isalnum() and c != "我" for c in action):
        return False
    if not any(action in unit for unit in source_units(quote).values()):
        return False
    # A possessive like 我朋友 cannot supply an actor. A later reference
    # to the player's friend as the recipient need not disqualify them.
    actor = re.search(r"我[^我]*", sentence)
    if (not actor or actor.start() >= sentence.index(action) + len(action) or possessive(actor.group())
            or re.match(r"我(?:自己)?的", actor.group()) or "我" not in quote):
        return False
    start = text.index(quote)
    # The next sentence cannot make this statement a question.
    if quote.endswith(("。", ".", "！", "!")):
        text = text[:start + len(quote)]
    return _asserted_span(text, start, start + len(quote))
