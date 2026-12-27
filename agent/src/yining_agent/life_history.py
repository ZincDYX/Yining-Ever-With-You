"""Keep authored character history distinct from mutable player memories.

A model decides whether a statement follows from a source. Code checks that
the source was in this turn's authorised view and the cited passages are real.
No dialogue, planned event or inferred mental state can enter the source set.
"""
from .memory.anchors import folded, locate


def character(card, *, critic=False):
    """Expose the same source IDs to the actor and the independent reviewer."""
    author = card.get("author", {})
    life = {k: card[k] for k in ("bio", "routine", "anchor") if card.get(k)}
    life.update({k: author[k] for k in ("past", "meeting", "turning") if author.get(k)})
    # Keep style guidance separate. In particular, example reactions and the
    # hypothetical reconciliation scene are not things Yining has done.
    fields = ("identity", "interests", "limits", "voice")
    if not critic:
        fields += ("address", "vulnerability", "delivery", "aspiration")
    # Surface a closed set of identifiers. Even a list of interests is
    # cited by its field name, never by inventing a database handle.
    keys = [*life, *(["interests"] if card.get("interests") else [])]
    return dict(life=life, life_keys=keys, **{k: card[k] for k in fields if card.get(k)})


def _sources(view, key):
    card = view.get("character", {})
    if key == "interests":
        return card.get("interests", ())
    if key in card.get("life", {}):
        return (card["life"][key],)
    # semantic.scene projects the first authorised line of each prop, excluding
    # quiz distractors, and only includes keepsakes after discovery. Do not
    # consult the global scene or a later revision of the story during review.
    for obj in view.get("scene", {}).get("objects", ()):
        if key == obj.get("id"):
            return tuple(obj.get(field) for field in ("canon", "background", "keepsake"))
    return ()


def _terms(text):
    text = "".join(ch for ch in folded(text).casefold() if ch.isalnum())
    return {text[i:i+2] for i in range(len(text) - 1)}


def check(view, claims):
    """Check verbatim references; unrelated real passages must not be enough.

    A shared term is a minimum anchor, not proof of entailment. The reviewer
    separately checks actor, time and all details. Executed actions and player
    testimony remain subject to the ordinary e-reference and receipt checks.
    """
    speech = view["以寧草稿"]["speech"]
    for claim in claims:
        # New wire format uses a key into the immutable turn snapshot.
        # The model need not transcribe a second copy of the source text.
        if isinstance(claim, str):
            sources = [item for item in _sources(view, claim) if isinstance(item, str) and item]
            if not sources:
                return "life_source"
            if not any(_terms(speech).intersection(_terms(item)) for item in sources):
                return "life_anchor"
            continue
        fragment, key, quote = claim
        if not locate(fragment, speech):
            return "life_fragment"
        if not key or not any(isinstance(s, str) and locate(quote, s) for s in _sources(view, key)):
            return "life_source"
        if not _terms(fragment).intersection(_terms(quote)):
            return "life_anchor"
    return ""
