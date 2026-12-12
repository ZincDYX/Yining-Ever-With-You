"""Weighted retrieval over already scoped, provenance-filtered candidates."""

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable, Sequence

from .models import EmbeddingProvider, MemoryPolicy, MemoryRecord, Mode
from .statements import normalize


def historical_preference(text: str) -> bool:
    """Distinguish an earlier preference from a reminder of the current one."""
    return "used to like" in text or (
        any(t in text for t in ("以前", "之前", "從前", "過去"))
        and any(t in text for t in ("喜歡", "偏好", "常喝", "愛喝", "喝什", "喝哪"))
    )


@dataclass(frozen=True)
class Candidate:
    memory: MemoryRecord
    score: float
    reason: str
    selected: bool


def _tokens(text: str) -> set[str]:
    compact = "".join(c for c in normalize(text) if c.isalnum())
    return set(compact) | {compact[i:i + 2] for i in range(len(compact) - 1)}


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not len(a) or len(a) != len(b):
        raise ValueError("invalid_embedding_shape")
    denominator = math.hypot(*a) * math.hypot(*b)
    if not denominator or not math.isfinite(denominator):
        raise ValueError("invalid_embedding_norm")
    cosine = sum(x * y for x, y in zip(a, b)) / denominator
    if not math.isfinite(cosine):
        raise ValueError("invalid_embedding_value")
    return min(1.0, max(0.0, (1 + cosine) / 2))


def rank(records: Iterable[MemoryRecord], query: str, now: datetime, mode: Mode,
         policy: MemoryPolicy, embedding: EmbeddingProvider | None) -> list[Candidate]:
    """Return the selected records first, with diagnostics for rejected candidates."""
    if mode == "NoMemory":
        return []
    if mode not in ("FullSystem", "StructuredMemory", "NaiveMemory"):
        raise ValueError("unknown_memory_mode")
    text = normalize(query)
    keywords = _tokens(text)
    wants = {
        "drink": ("喝", "茶", "飲", "水", "咖啡", "drink", "tea", "water"),
        "book": ("書", "讀", "小說", "book"),
        "music": ("音樂", "聽", "music"),
    }
    requested = {key for key, hints in wants.items() if any(h in text for h in hints)}
    past = historical_preference(text)
    shared = any(h in text for h in ("上次", "一起", "共同", "經歷", "做了什", "together"))
    naive = mode == "NaiveMemory"
    scored = []
    ignored = []
    query_vector = None
    for m in records:
        history = ((past or naive) and m.kind == "preference"
                   and m.expires_at is None and m.status == "superseded")
        if (m.status != "active" and not history) or m.valid_from > now:
            ignored.append(Candidate(m, 0, m.status, False))
            continue
        if m.expires_at and m.expires_at <= now:
            ignored.append(Candidate(m, 0, "expired", False))
            continue
        content = _tokens(m.content + " " + m.value)
        rel = len(content & keywords) / max(1, len(content | keywords))
        method = "ngram"
        if embedding is not None and not naive and m.kind == "episode":
            try:
                if query_vector is None:
                    query_vector = embedding.embed(query)
                rel = _cosine(query_vector, embedding.embed(m.content))
                method = "cosine"
            except (ValueError, TypeError, ArithmeticError, RuntimeError, OSError):
                method = "ngram_fallback"
        priority = 0
        if not naive:
            if m.kind == "preference" and (m.key in requested or not requested and not shared):
                priority = 5 if history else 4 if m.expires_at else 3
                method = "exact_" + m.key
                rel = 1.0
            elif m.kind == "episode" and shared:
                priority = 2
            elif m.kind == "relationship" and "約" in text:
                priority = 2
            if any(obj_id in text for obj_id in m.object_ids):
                priority, rel, method = 5, 1.0, "object_id"
        age = max(0.0, (now - m.created_at).total_seconds())
        recency = math.exp(-age / policy.recency_tau_seconds)
        w = policy.weights
        score = rel if naive else w.relevance * rel + w.recency * recency + w.importance * m.importance
        scored.append((priority, score, m.created_at, method, m))
    seen = set()
    free = policy.max_context_bytes
    selected = []
    for _, score, _, method, m in sorted(scored, key=lambda x: x[:3], reverse=True):
        # Upper bound the UTF-8 bytes before projecting a smaller prompt payload.
        size = len(m.model_dump_json().encode("utf-8"))
        key = m.kind, m.key, m.value, m.status, m.content
        if key in seen:
            reason = "duplicate"
        elif len(selected) >= policy.top_k:
            reason = "top_k"
        elif size > free:
            reason = "budget"
        else:
            seen.add(key)
            free -= size
            selected.append(Candidate(m, score, method, True))
            continue
        ignored.append(Candidate(m, score, reason, False))
    return selected + ignored
