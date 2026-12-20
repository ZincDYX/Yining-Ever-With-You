"""Translate affect into a bounded, capability-friendly expression request."""

from .models import DEFAULT, Appraisal, Expression, PsychologicalState, PsychologyConfig


class ExpressionPolicy:
    def __init__(self, config: PsychologyConfig = DEFAULT):
        self.config = config

    def dominant(self, state: PsychologicalState) -> str:
        """Choose by priority, with a lower exit threshold to prevent flicker."""
        thresholds = self.config.thresholds
        for emotion in ("anger", "anxiety", "sadness", "relief", "surprise", "joy"):
            margin = thresholds.hysteresis if state.active_emotion == emotion else 0
            if state.affect[emotion] >= getattr(thresholds, emotion) - margin:
                return emotion
        return "neutral"

    def choose(self, state: PsychologicalState) -> Expression:
        """Return a presentation strategy, never an instruction to change the scene."""
        emotion = self.dominant(state)
        strength = state.affect.get(emotion, 0)
        direct = (1 - state.traits["attachment_avoidance"]) * state.relationship["trust"]
        if emotion == "anger":
            if max(strength, direct) >= self.config.thresholds.direct_expression:
                spec = ("angry", "state_boundary", "serious", 0.88, "none", "player")
            else:
                spec = ("neutral", "pause", "reserved", 0.90, "look_away", "away")
        elif emotion == "sadness":
            spec = ("sad", "explain_loss", "soft", 0.92, "look_away", "away")
        elif emotion == "anxiety":
            spec = ("sad", "clarify", "questioning", 0.95, "head_tilt", "player")
            strength *= 0.65
        elif emotion == "relief":
            spec = ("relaxed", "repair", "gentle", 0.98, "nod", "player")
        elif emotion == "joy":
            spec = ("happy", "share", "bright", 1.05, "nod", "player")
        elif emotion == "surprise":
            spec = ("surprised", "notice", "curious", 1.04, "head_tilt", "player")
        else:
            spec = ("neutral", "listen", "gentle", 1.0, "none", "player")
        preset, strategy, tone, rate, gesture, gaze = spec
        return Expression(
            preset=preset, weight=0 if preset == "neutral" else min(0.9, strength),
            transition_seconds=self.config.time_seconds.transition,
            strategy=strategy, tone=tone, rate=rate, gesture=gesture, gaze=gaze,
        )


# Only an accepted semantic event can change delivery. These notes direct the
# generative actor, and are never dialogue, evidence or input classifiers.
PERFORMANCE = {
    "keepsake": "被惦記有點開心。接對方叮嚀的那件事，像兩個很熟的人在講話。",
    "hold_smile": "你還能開玩笑，卻忍不住在意一個小細節。只知道對方心動，不能指控出軌。",
    "fixation": "你突然安靜下來。先弄清楚對方到底在說什麼。若有證據顯示前後說法不一樣，"
                "可以只問那個落差。否則就眼前這件事，問最想弄清的一點，或說你需要緩一下。",
    "unclench": "誤會解開了，收回猜疑。鬆口氣，可能還有點不好意思。",
    "guarded_repair": "聽到對方在道歉，但還有件事不放心。別替對方承諾或直接宣稱和好。",
}


def relationship_delivery(state: PsychologicalState, base: Expression,
                          events: list[Appraisal], turn_id: str) -> Expression:
    """Project the last admitted turn only. A discredited claim cannot drive a later performance."""
    if not events or events[-1].turn_id != turn_id:
        return base
    kind = events[-1].kind
    bond = state.relationship
    tension = .55 * bond["cognitive_jealousy"] + .45 * bond["emotional_jealousy"]
    if kind in ("attraction", "betrayal"):
        # Suspicion is never promoted to a confession, even at minimum trust.
        cold = kind == "betrayal"
        intensity = min(.91, .32 + tension + .18 * (1 - bond["trust"]))
        return base.model_copy(update=dict(
            preset="angry" if cold else "happy", weight=intensity * (.56 if cold else .72),
            strategy="fixation" if cold else "hold_smile", tone="still" if cold else "clinging",
            rate=round((.96 if cold else 1.02) - .18 * intensity, 3),
            gesture="none" if cold else "head_tilt", gaze="player"))
    if kind == "care" and bond["trust"] >= .58 and tension < .2:
        return base.model_copy(update=dict(preset="happy", weight=.42, strategy="keepsake",
                                           tone="fond", rate=.98, gesture="head_tilt", gaze="player"))
    if kind == "denial":
        return base.model_copy(update=dict(preset="relaxed", weight=.45, strategy="unclench",
                                           tone="relieved", rate=.99, gesture="nod", gaze="player"))
    if kind == "apology":
        issue = next((e.kind for e in reversed(events[:-1])
                      if e.kind in ("betrayal", "breach", "mistake")), None)
        if issue == "betrayal":
            return base.model_copy(update=dict(preset="sad", weight=.39, strategy="guarded_repair",
                                               tone="soft", rate=.92, gesture="nod", gaze="player"))
    return base
