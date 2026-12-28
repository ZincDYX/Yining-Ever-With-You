"""Bind model extractions to actual spans. Script folding is for comparison only."""
from functools import lru_cache

from .statements import canonical_value, normalize


@lru_cache(maxsize=1)
def _converter():
    from opencc import OpenCC
    return OpenCC("t2s")


def folded(text):
    return _converter().convert(text)


def locate(span, text):
    """Return the original spelling. Never reconstruct an absent or ambiguous quote."""
    if not span or not span.strip():
        return ""
    if span in text:
        return span
    target = folded(span)
    source = folded(text)
    if not target or len(source) != len(text) or len(target) != len(span):
        return ""
    start = source.find(target)
    if start < 0 or source.find(target, start + 1) >= 0:
        return ""
    original = text[start:start + len(span)]
    return original if folded(original) == target else ""


_DOMAINS = {
    "drink": {"飲品", "飲料", "茶飲", "茶類"},
    "music": {"音樂", "曲風"},
    "book": {"讀物", "閱讀", "書籍"},
}

PREFERENCE_LABELS = {"drink": "飲品偏好", "music": "音樂偏好", "book": "閱讀偏好"}


def outside_catalogue(literal):
    try:
        canonical_value(literal)
    except ValueError:
        return True
    return False


def open_preference(attribute, literal, domain):
    """A reviewed non-catalogue value may be a note, never a scene selection."""
    return (domain in PREFERENCE_LABELS and folded(attribute) == folded(PREFERENCE_LABELS[domain])
            and outside_catalogue(literal))


def preference(attribute, value, previous=None, domain_id="attribute"):
    """An allowed drink name alone cannot turn a possession into a preference."""
    try:
        category, canonical = canonical_value(value)
    except ValueError:
        return "", value
    if domain_id != "attribute":
        if category != domain_id:
            return "", value
        return category, canonical
    domain = normalize(attribute).removeprefix("偏好").removesuffix("偏好")
    if folded(domain) in {folded(k) for k in _DOMAINS.get(category, ())} or (
            previous and previous.kind == "preference" and previous.key == category):
        return category, canonical
    return "", value
