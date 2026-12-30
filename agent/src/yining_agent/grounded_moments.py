"""Bind a separately reviewed relationship disclosure to the player's words."""

import re

from .grounded_facts import _asserted_span
from .memory.anchors import folded, locate
from .memory.proofs import source_units
from .memory.subjects import possessive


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
    sentences = list(re.finditer(r"[^。！？.!?\n]+[。！？.!?]?", text))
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
    if (not actor or actor.start() > sentence.index(action) or possessive(actor.group())
            or "我" not in quote):
        return False
    start = text.index(quote)
    # The next sentence cannot make this statement a question.
    if quote.endswith(("。", ".", "！", "!")):
        text = text[:start + len(quote)]
    return _asserted_span(text, start, start + len(quote))
