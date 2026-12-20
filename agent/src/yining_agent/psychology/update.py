"""Deterministic event folding and wall-clock recovery."""

from datetime import datetime
from math import exp

from ..story import DATES

from .models import DEFAULT, Appraisal, PsychologicalState, PsychologyConfig
from .policy import ExpressionPolicy


def _clip(value: float) -> float:
    return min(1.0, max(0.0, value))


class StateUpdater:
    def __init__(self, config: PsychologyConfig = DEFAULT):
        self.config = config
        self.policy = ExpressionPolicy(config)

    def initial(self, now: datetime) -> PsychologicalState:
        return PsychologicalState(
            version=self.config.version, updated_at=now, traits=self.config.traits,
            relationship=self.config.relationship, affect=self.config.affect,
        )

    def decay(self, state: PsychologicalState, now: datetime) -> PsychologicalState:
        """Recover toward baselines; trust is deliberately independent of elapsed time."""
        times = self.config.time_seconds
        dt = min(times.max_gap, max(0.0, (now - state.updated_at).total_seconds()))
        relationship = dict(state.relationship)
        for name in ("cognitive_jealousy", "emotional_jealousy"):
            base = self.config.relationship[name]
            relationship[name] = base + (relationship[name] - base) * exp(-dt / getattr(times, name))
        affect = {
            name: base + (state.affect[name] - base) * exp(-dt / times.affect)
            for name, base in self.config.affect.items()
        }
        return self._next(state, max(now, state.updated_at), relationship, affect)

    def _next(self, state: PsychologicalState, now: datetime, relationship: dict[str, float],
              affect: dict[str, float], event_id: str | None = None) -> PsychologicalState:
        updated = PsychologicalState(
            version=state.version, updated_at=now, traits=state.traits, relationship=relationship,
            affect=affect, source_event_ids=state.source_event_ids + ([event_id] if event_id else []),
            active_emotion=state.active_emotion,
        )
        return updated.model_copy(update={"active_emotion": self.policy.dominant(updated)})

    def apply(self, state: PsychologicalState, event: Appraisal) -> PsychologicalState:
        """Apply one vetted, unique event. The LLM has no path to numeric state writes."""
        if event.event_id in state.source_event_ids:
            return state
        state = self.decay(state, event.timestamp)
        g = self.config.gains
        relation = dict(state.relationship)
        trait = state.traits["attachment_anxiety"]
        if event.kind == "overnight":
            # One explicit chapter transition, independent of the real time spent offline.
            k = DATES.recovery
            affect = {name: v + k * (self.config.affect[name] - v) for name, v in state.affect.items()}
            for name in ("cognitive_jealousy", "emotional_jealousy"):
                relation[name] += k * .5 * (self.config.relationship[name] - relation[name])
            if relation["trust"] <= DATES.edge:
                worry = .18 + .16 * trait
                for name in ("anxiety", "negative_affect", "sadness"):
                    affect[name] = _clip(max(affect[name], state.affect[name]) + worry)
                affect["joy"] = _clip(min(affect["joy"], state.affect["joy"]) - worry)
                relation["cognitive_jealousy"] = _clip(state.relationship["cognitive_jealousy"] + worry / 2)
            return self._next(state, state.updated_at, relation, affect, event.event_id)
        evidence = event.certainty * event.relationship_relevance * event.intensity
        positive = evidence * max(0, event.goal_congruence)
        loss = evidence * max(0, -event.goal_congruence)
        confirmed = event.status == "confirmed" and bool(event.evidence_refs)
        repair = positive if confirmed and event.kind in ("clarification", "denial", "apology") else 0
        if confirmed:
            delta = {"betrayal": -.31, "recall": .055, "apology": .025}.get(event.kind, 0.)
            if event.evaluated:
                # Evidence places a ceiling on trust impact, subjective appraisal
                # determines its magnitude. Unconfirmed perceptions cannot move trust.
                delta *= .4 + .6 * evidence
            relation["trust"] = _clip(relation["trust"] + delta)
        if confirmed and event.kind in ("breach", "fulfillment"):
            relation["trust"] = _clip(relation["trust"] + g.trust * (positive - loss))

        # Ambiguous threats can prompt a question. They cannot establish a breach.
        uncertainty = event.relationship_relevance * event.intensity * (1 - event.certainty)
        threat = {"none": 0.0, "uncertain": uncertainty,
                  "confirmed": loss if confirmed else uncertainty}[event.relation_threat]
        if event.evaluated:
            # A belief can produce worry, never a confirmed accusation.
            threat = event.perceived_threat * event.intensity * event.relationship_relevance
        jc = _clip(relation["cognitive_jealousy"] + g.cognitive * trait * threat - g.clear * repair)
        mix = threat * (g.direct_threat + (1 - g.direct_threat) * jc)
        je = _clip(relation["emotional_jealousy"] + g.emotional * mix - g.relief * repair)
        relation.update(cognitive_jealousy=jc, emotional_jealousy=je)
        uncertain_threat = threat if event.relation_threat == "uncertain" or (event.evaluated and not confirmed) else 0
        blame = event.perceived_responsibility if confirmed or event.kind == "impression" else 0
        control = event.coping_potential
        surprise = event.intensity if event.kind == "surprise" else uncertain_threat
        changes = {
            "positive_affect": g.positive * positive,
            "negative_affect": g.negative * (loss + uncertain_threat - repair),
            "joy": g.positive * positive,
            "anger": g.anger * loss * blame * control,
            "sadness": g.sadness * loss * (1 - blame * control),
            "anxiety": g.anxiety * (trait * uncertain_threat * (1 - relation["trust"] / 2) - repair),
            "fear": g.fear * uncertain_threat * (1 - control),
            "frustration": g.frustration * loss * (1 - control),
            "surprise": g.surprise * surprise,
            "relief": g.relief * repair,
            "calmness": g.calmness * (positive - loss - uncertain_threat),
        }
        affect = {
            name: _clip(value + min(g.max_affect_delta, max(-g.max_affect_delta, changes[name])))
            for name, value in state.affect.items()
        }
        return self._next(state, state.updated_at, relation, affect, event.event_id)
