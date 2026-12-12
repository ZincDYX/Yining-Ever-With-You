"""Evidence vocabulary shared by persistence, replay and diagnostics."""

import re

from ..memory import MemoryRecord, normalize
from .models import Appraisal

# Match complete statements, preserving negation and punctuation in player text.
_STATEMENTS = {
    "promise": r"(?:我們)?約好(?:了)?(?:在遊戲裡)?(?:下次)?一起看書",
    "fulfillment": r"(?:在遊戲裡)?我(?:遵守|履行|兌現)了?我們(?:在遊戲裡)?的(?:約定|承諾)",
    "breach": (
        r"(?:在遊戲裡[, ]*)?我(?:在遊戲裡)?(?:確實|承認我?)?故意"
        r"(?:違(?:反|背)了?(?:我們|和你)?的?(?:約定|承諾)|違約了?|失約了?)"
    ),
    "clarification": (
        r"(?:這|那)?(?:其實)?是(?:一場|個)?誤會(?:[, ]*我沒有違約)?"
        r"|我誤會了|我沒有(?:故意)?(?:違約|違反我們的約定)"
    ),
    "uncertainty": r"我(?:擔心|不確定)(?:我|我們)?(?:可能|會不會|會)?(?:違約|違反約定|失約)",
    "disappointment": r"我們(?:原本|本來)?約好(?:一起)?看的書找不到了",
    "surprise": r"我有個驚喜要給你",
}

LABELS = {
    "promise": "玩家提出在遊戲裡約好一起看書",
    "fulfillment": "玩家自述履行了遊戲中的約定",
    "breach": "玩家在情境中自述故意違約",
    "clarification": "玩家澄清了先前的誤解",
    "uncertainty": "對約定有疑慮，仍待釐清",
    "disappointment": "玩家說原先要看的書找不到了",
    "surprise": "玩家提到驚喜，內容未定",
}

# relevance, congruence, certainty, responsibility, coping, threat, intensity
_RULES = {
    "promise": (0.8, 0.5, 1.0, 0.0, 0.8, "none", 0.5),
    "fulfillment": (1.0, 1.0, 0.9, 1.0, 0.9, "none", 0.9),
    "breach": (1.0, -1.0, 0.95, 1.0, 0.9, "confirmed", 1.0),
    "clarification": (1.0, 1.0, 1.0, 0.0, 0.9, "none", 0.9),
    "uncertainty": (0.9, -0.4, 0.2, 0.0, 0.6, "uncertain", 0.8),
    "disappointment": (0.9, -0.9, 0.95, 0.0, 0.2, "none", 0.95),
    "shared": (0.75, 0.85, 1.0, 0.0, 0.9, "none", 0.8),
    "surprise": (0.6, 0.1, 0.8, 0.0, 0.8, "none", 1.0),
}


def classify(text: str) -> str | None:
    """Extract a constrained claim, leaving ordinary social exchanges unclassified."""
    value = normalize(text).translate(str.maketrans("兑惊给场", "兌驚給場"))
    return next((kind for kind, pattern in _STATEMENTS.items() if re.fullmatch(pattern, value)), None)


def appraise(m: MemoryRecord, kind: str, commitment: str | None = None) -> Appraisal:
    """Construct event metadata solely from normalized, provenance-bearing records."""
    relevance, goal, certainty, responsibility, coping, threat, intensity = _RULES[kind]
    if m.observation is not None:
        certainty = 1.0
    refs = [m.id] + ([commitment] if commitment else [])
    return Appraisal(
        event_id=m.id, kind=kind, source_kind=m.source_kind, source_ref=m.source_ref,
        timestamp=m.created_at, session_id=m.session_id, turn_id=m.turn_id,
        relationship_relevance=relevance, goal_congruence=goal, certainty=certainty,
        perceived_responsibility=responsibility, coping_potential=coping, relation_threat=threat,
        intensity=intensity, evidence_refs=refs,
        status="unconfirmed" if m.status == "unconfirmed" else "confirmed",
    )
