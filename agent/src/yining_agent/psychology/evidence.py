"""Evidence vocabulary shared by persistence, replay and diagnostics."""

import re

from ..memory import MemoryRecord, normalize
from .models import Appraisal

HYPOTHESES = frozenset(("uncertainty", "attraction"))

# Match complete statements, preserving negation and punctuation in player text.
_STATEMENTS = {
    "betrayal": r"(?:在遊戲裡[, ]*)?我(?:承認我?|真的|已經|其實)?(?:出軌了?|劈腿了?|背著你和別人交往了?)",
    "attraction": (r"我(?:好像|可能|最近|有點)?(?:(?:喜歡上|愛上|喜歡)了?(?:別人|其他人|另一個人|別的女生|別的男生)了?"
                   r"|對(?:別人|其他人|另一個人|別的女生|別的男生)(?:有好感|心動了?))"),
    "denial": r"(?:是誤會[, ]*)?我(?:沒有|沒)(?:出軌|劈腿|喜歡上別人|喜歡別人)",
    "apology": r"對不起[, ]*(?:我會遵守約定|我願意改|我知道錯了|我會好好聽你說)",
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
    "care": "玩家向以寧表達關心或愛意",
    "dismissal": "玩家明確貶低以寧的感受",
    "disclosure": "玩家坦白一件影響兩人關係的事",
    "breakup": "玩家向以寧提出分手",
    "betrayal": "玩家在劇情中明確自述背叛",
    "attraction": "玩家提及對他人心動，尚待釐清",
    "denial": "玩家澄清先前關於感情的話",
    "apology": "玩家道歉",
    "forgot": "再次問起剛講過的物品",
    "mistake": "記混了以寧說過的細節",
    "recall": "記住了以寧說過的細節",
    "overnight": "新一次約會開始",
    "promise": "玩家提出約定，具體內容以原始證據為準",
    "fulfillment": "已確認約定履行",
    "breach": "玩家在情境中自述故意違約",
    "clarification": "玩家澄清了先前的誤解",
    "uncertainty": "對約定有疑慮，仍待釐清",
    "disappointment": "玩家說原先要看的書找不到了",
    "surprise": "玩家提到驚喜，內容未定",
}

# relevance, congruence, certainty, responsibility, coping, threat, intensity
_RULES = {
    "care": (.8, .85, .9, .0, .9, "none", .75),
    "dismissal": (.8, -.8, .9, .65, .6, "none", .7),
    "disclosure": (0., 0., 0., 0., 0., "none", 0.),
    "breakup": (0., 0., 0., 0., 0., "none", 0.),
    "betrayal": (1., -1., 1., 1., .85, "confirmed", 1.),
    "attraction": (.95, -.45, .25, .0, .6, "uncertain", .95),
    "denial": (1., 1., 1., .0, .9, "none", .85),
    "apology": (1., .55, 1., .0, .9, "none", .65),
    "forgot": (.7, -.65, 1., .1, .5, "none", .65),
    "mistake": (.85, -.85, 1., .3, .5, "none", .9),
    "recall": (.9, .9, 1., .0, .9, "none", .9),
    "overnight": (0., 0., 1., 0., 0., "none", 0.),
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
    value = normalize(text).translate(str.maketrans("兑惊给场轨别点经实着动愿听错爱", "兌驚給場軌別點經實著動願聽錯愛"))
    return next((kind for kind, pattern in _STATEMENTS.items() if re.fullmatch(pattern, value)), None)


def appraise(m: MemoryRecord, kind: str, commitment: str | None = None) -> Appraisal:
    """Construct event metadata solely from normalized, provenance-bearing records."""
    relevance, goal, certainty, responsibility, coping, threat, intensity = _RULES[kind]
    if m.observation is not None:
        certainty = 1.0
    refs = [m.id] + ([commitment] if commitment else [])
    return Appraisal(
        overnight_rest=kind == "overnight" and m.source_kind == "date" and m.key == "calendar_rest",
        event_id=m.id, kind=kind, source_kind=m.source_kind, source_ref=m.source_ref,
        timestamp=m.created_at, session_id=m.session_id, turn_id=m.turn_id,
        relationship_relevance=relevance, goal_congruence=goal, certainty=certainty,
        perceived_responsibility=responsibility, coping_potential=coping, relation_threat=threat,
        intensity=intensity, evidence_refs=refs, requires_appraisal=m.linked,
        status="unconfirmed" if m.status == "unconfirmed" else "confirmed",
    )
