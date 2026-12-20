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
    "keepsake": "戀人主動關心你。先接住那份好意，偷偷流露想獨佔這一刻的小心思。不要猜疑。",
    "hold_smile": "你很怕被取代，偏偏笑得很甜。抓住對方原話裡一個刺耳的小細節，"
                  "像在撒嬌，卻認真追問還有什麼只會給你一個人。只知道心動，不能指控出軌。",
    "fixation": "你越慌越平靜。用對方剛說的字眼，說出一個過分私密的願望，讓人感到你多想獨佔對方。"
                "前半句像在哄戀人，停一下，後半句平靜地透露你連戀人想著誰都會嫉妒。不要套用一般的傷心或生氣台詞。",
    "unclench": "誤會解開了，收回猜疑，鬆口氣，再有點難為情地承認自己剛才有多在意。",
    "guarded_repair": "接受對方在道歉，執著還沒退乾淨。只說此刻還放不下的感覺，不替對方承諾，也不宣稱和好。",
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
            gesture="head_tilt", gaze="player"))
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
