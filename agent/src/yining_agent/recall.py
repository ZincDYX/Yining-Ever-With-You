"""Bounded, turn-local evidence selection for model dialogue."""

from math import isfinite

from . import semantic
from .contracts import CATALOG, Intent
from .memory.retrieval import _tokens
from .planning import allowed

POOL_LIMIT = 32
CONTEXT_LIMIT = 6


def eligible(records, frame, decision, now, notes):
    """Apply provenance and time boundaries before any text leaves the store."""
    return current(records, now, notes, include_old=frame.historical and not decision.replaces)


def current(records, now, notes, *, include_old=False):
    return [m for m in semantic.valid_records(records)
            if (notes or m.kind != "note") and m.valid_from <= now
            and (not m.expires_at or m.expires_at > now)
            and (m.status == "active" or (
                include_old and (m.kind == "preference" or m.kind == "note" and notes)
                and m.status == "superseded" and m.expires_at is None))]


async def retrieve(provider, player, frame, decision, records, trace, *, expanded=False):
    if not records:
        trace.update(retriever="empty", pool_size=0)
        return []
    query = (frame.search + " " + player).strip()
    terms = _tokens(query)

    def priority(m):
        # Typed arguments come from the model, not a second intent classifier.
        return (m == decision.prior, m.kind == "note" and m.key == frame.note,
                bool(frame.target and frame.target in m.object_ids),
                m.status == "superseded" and frame.historical)

    def relevance(m):
        tokens = _tokens(m.content)
        return len(tokens & terms) / max(1, len(tokens | terms))

    # Preserve recent material alongside lexical matches on long profiles.
    ranked = sorted(records, key=lambda m: (priority(m), relevance(m)), reverse=True)
    pool = ranked[:POOL_LIMIT]
    if len(records) > POOL_LIMIT:
        first = ranked[:POOL_LIMIT // 2]
        pool = (first + [m for m in records if m not in first])[:POOL_LIMIT]
    if expanded:
        # Reserve semantic, temporal and linked candidates before applying a lexical cutoff.
        # Small profiles get complete semantic coverage, even with no overlapping characters.
        anchors = {r.id for r in ranked[:8]}
        linked = [r for r in records if anchors.intersection(r.related_event_ids)]
        pools = [ranked[:32], records[:16], linked[:16], records[::max(1, len(records) // 48)], records]
        by_id = {r.id: r for group in pools for r in group}
        pool = list(by_id.values())[:128]
    trace.update(retriever="model_query", pool_size=len(pool))
    rerank = getattr(provider, "rerank", None)
    if query and callable(rerank):
        docs = [f"{m.kind} ({m.status}) {m.content}" for m in pool]
        scores = await rerank(query, docs)
        if (not isinstance(scores, list) or len(scores) != len(pool)
                or any(type(x) not in (float, int) or not isfinite(x) or not 0 <= x <= 1 for x in scores)):
            raise ValueError("invalid_ranking")
        ordered = sorted(zip(pool, scores), key=lambda pair: pair[1], reverse=True)
        trace.update(retriever="rerank", scores=[round(s, 4) for _, s in ordered[:CONTEXT_LIMIT]])
        # The expanded actor treats a strong direct question differently
        # from a fragmentary follow-up. Exclude weak off-topic distractors.
        direct = expanded and getattr(frame, "speaker", None) == "question" and ordered[0][1] >= .4
        cutoff = .1 if direct else .01
        pool = [m for m, s in ordered if s >= cutoff or any(priority(m))]
    if decision.prior and decision.prior in records:
        pool = [decision.prior] + [m for m in pool if m.id != decision.prior.id]
    if expanded:
        # Never put unrelated, low-score records back into a ranked result.
        # Without a reranker retain the recent fallback for short follow-ups.
        for m in ([] if callable(rerank) and query else records[:4]):
            if m not in pool[:8]:
                pool.insert(min(len(pool), 6), m)
        return list({m.id: m for m in pool}.values())[:10]
    return pool[:CONTEXT_LIMIT]


def options(req, candidates):
    """Only allow a choice backed by a current preference or a witnessed inspection."""
    choices = []
    for i, record in enumerate(candidates):
        if record.status != "active":
            continue
        for item in CATALOG.values():
            preference = record.entry.category == "preference" and record.entry.value == item.name
            observed = (record.kind == "episode" and record.observation is not None
                        and record.key == "inspect" and item.id in record.object_ids
                        and {"yining", "player"} <= set(record.observation.participants))
            if ((preference or observed) and allowed(req, Intent(type="point_at", target_id=item.id))):
                choices.append(dict(ref=f"m{i}", target=item.id, name=item.name))
    return choices


def unique_point(req, cited):
    """Ground a recommendation only when its approved citations identify one prop."""
    targets = {item["target"] for item in options(req, cited)}
    if len(targets) == 1:
        return Intent(type="point_at", target_id=targets.pop())
    return None


def bind(reaction, choices):
    if not reaction.choice:
        return None
    selected = [row for row in choices if row["ref"] == reaction.choice]
    if len(selected) != 1 or not reaction.accept or reaction.choice not in reaction.refs:
        raise ValueError("unknown_memory")
    return Intent(type="point_at", target_id=selected[0]["target"])
