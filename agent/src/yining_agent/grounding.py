"""Time and provenance checks. These functions cannot generate a response or a write."""
import re

from . import attribution, recall
from .memory.retrieval import _tokens
from .memory.subjects import possessive

# Explicit time bounds can constrain a model's search. With no unambiguous
# bound, let the model resolve the question from context.
_ORIGINAL = re.compile(r"最(?:早|初)|一開始|一开始|第一(?:次|個|个).{0,8}(?:叫|名|提)")
_OLD = re.compile(r"原(?:來|来|本)|(?:改(?:成|名|口|動|动)?|更換|更换|換|换)(?:之|以)?前|以前|曾經|曾经|先前|起初")
_NOW = re.compile(r"現在|现在|目前|如今|最新|當前|当前|後來|后来|(?:改(?:名|口)?|換|换)(?:以|之)?[後后]")
_QUERY = re.compile(r"[?？]|什[麼么]|哪(?:一|種|种|個|个|類|类)|幾|几|記得|记得|想得起|還記|还记")


# Schema facets only constrain evidence. Never infer a preference, relationship
# event or spoken answer from these labels. Unknown facets require a judge.
_FACETS = {
    "music": re.compile(r"音[樂乐]|[聽听]|曲風|曲风|樂曲|乐曲"),
    "drink": re.compile(r"飲料|饮料|飲品|饮品|喝|茶|咖啡"),
    "book": re.compile(r"書|书|讀|读|看(?:的|哪|什)|小說|小说|詩集|诗集|散文"),
}


def facet(text):
    hits = [key for key, pattern in _FACETS.items() if pattern.search(text)]
    return hits[0] if len(hits) == 1 else ""


def property_of(record):
    if record.kind == "preference":
        return record.key
    if record.report and record.report.preference:
        return record.key.rsplit(".", 1)[-1]
    if record.kind == "note":
        return facet(record.value)
    return ""


def compatible(record, requested):
    # Only disqualify explicit contradictions. Other evidence must still
    # undergo the ordinary independent judge unless it passes exact().
    actual = property_of(record)
    return not requested or not actual or actual == requested


def bounds(text):
    if not _QUERY.search(text):
        return ""
    old = _OLD.search(text) or _ORIGINAL.search(text)
    now = _NOW.search(text)
    if old and now:
        return "both"
    if now:
        return "current"
    if old:
        return "former"
    return ""


def select(rows, window, text, now, notes):
    """Use valid records only. Never resurrect a correction or a temporary value."""
    eligible = recall.current(rows, now, notes, include_old=window != "current")
    if window != "former":
        return eligible
    # A closed version only displaces the active value of the same property.
    # Unchanged facts (e.g. a childhood address) are still eligible.
    versions = {}
    for row in eligible:
        if row.status == "superseded":
            versions.setdefault((row.kind, row.key), []).append(row)
    oldest = bool(_ORIGINAL.search(text))
    excluded = set()
    for entries in versions.values():
        # Store order is newest insertion first even on a frozen clock.
        chosen = entries[-1] if oldest else entries[0]
        excluded.update(x.id for x in entries if x.id != chosen.id)
    return [r for r in eligible if r.id not in excluded and
            (r.status != "active" or (r.kind, r.key) not in versions or r.expires_at)]


def rank(rows, player):
    """Reserve space for personal evidence before filling with recent narrative."""
    query = _tokens(player)
    def score(m):
        overlap = sum(len(w) ** 2 for w in query.intersection(_tokens(m.value + m.content)))
        if m.report:
            owner = attribution.person_key(m.report.owner)
            if any(piece in player for piece in _tokens(owner) if len(piece) >= 2):
                overlap += 32
        if m.key.startswith("topic_") and m.key[6:] in player:
            overlap += 32
        return overlap
    facts = sorted((m for m in rows if m.kind in ("preference", "note")), key=score, reverse=True)
    others = sorted((m for m in rows if m.kind not in ("preference", "note")), key=score, reverse=True)
    return (facts[:12] + others[:4])


def exact(reading, draft, plan, packet, candidates):
    """Two independent model calls must agree on one literal, read-only answer.

    No writer output reaches the input reader. The writer is not given the
    reader's selection. Require the same immutable id, time and verbatim value.
    Anything longer, ambiguous or with side effects needs the ordinary judge.
    """
    choice = reading._selection
    if (not choice or not draft or not reading._personal_query or reading.speaker != "question"
            or reading.claims or reading.event != "none" or reading.action != "none"
            or reading.page_choice != "none" or reading.confidence < .9
            or packet.get("detail") or packet.get("options") or draft.more
            or packet.get("window") != reading._period or reading._period == "both"):
        return False
    if any(packet["proposal"].get(k) for k in
           ("action", "claims", "note", "fact", "additional", "event", "testimony", "new_facts")):
        return False
    ref, value = choice
    if (len(plan.refs) != 1 or len(draft.line.refs) != 1 or draft.line.refs[0] != ref
            or plan.move != "speak" or plan.movement != "stay" or plan.gaze != "player"
            or not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9]{2,16}", value)
            or plan.speech.strip().rstrip("。！.!") != value):
        return False
    source = candidates[int(plan.refs[0][1:])]
    if source.id != draft.ids.get(ref) or source.expires_at:
        return False
    if source.status == "superseded" and reading._period != "former":
        return False
    player = packet["player"]
    if re.search(r"[他她牠]|我們|我们|和我|跟我|各自|分別|分别", player):
        return False
    requested = facet(player)
    if source.kind == "preference":
        return (requested == source.key and source.value == value and "我" in player and not possessive(player)
                and not any(m.report and attribution.person_key(m.report.owner) in player
                            for m in candidates))
    if source.kind != "note":
        return False
    if source.report:
        owner = attribution.person_key(source.report.owner)
        return bool(requested and requested == property_of(source)
                    and source.report.preference and source.report.preference == value
                    and len(owner) >= 2 and owner[-2:] in player)
    # Open text is not a typed preference. The answer must be a literal
    # suffix of a witnessed assertion, not a subject or generated phrase.
    return (compatible(source, requested) and not possessive(player) and source.key.startswith("topic_")
            and source.key[6:] in player and source.value.count(value) == 1
            and source.value.rstrip("。！.了").endswith(value)
            and value not in packet["player"] and value not in source.key)
