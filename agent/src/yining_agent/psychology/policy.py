"""Translate affect into a bounded, capability-friendly expression request."""

from .models import DEFAULT, Expression, PsychologicalState, PsychologyConfig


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
