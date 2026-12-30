"""Deterministic event folding and wall-clock recovery."""

from datetime import datetime
from math import exp

from ..story import DATES

from .models import DEFAULT, Appraisal, PsychologicalState, PsychologyConfig
from .policy import ExpressionPolicy


def _clip(value: float) -> float:
    return min(1.0, max(0.0, value))


def _move(value: float, impulse: float) -> float:
    """Integrate a signed change into remaining range, without hard saturation."""
    return _clip(value + impulse * (1 - value if impulse > 0 else value))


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
        # Live appraisals advance on evidence, never on polling cadence or API latency.
        if state.model_affect:
            return state.model_copy(update={"updated_at": max(now, state.updated_at)})
        times = self.config.time_seconds
        dt = min(times.max_gap, max(0.0, (now - state.updated_at).total_seconds()))
        relationship = dict(state.relationship)
        for name in ("cognitive_jealousy", "emotional_jealousy"):
            base = self.config.relationship[name]
            relationship[name] = base + (relationship[name] - base) * exp(-dt / getattr(times, name))
        affect = {
            name: base + (state.affect[name] - base) * exp(-dt / (times.affect * (1 + 9 * state.persistence)))
            for name, base in self.config.affect.items()
        }
        return self._next(state, max(now, state.updated_at), relationship, affect)

    def _next(self, state: PsychologicalState, now: datetime, relationship: dict[str, float],
              affect: dict[str, float], event_id: str | None = None) -> PsychologicalState:
        updated = PsychologicalState(
            version=state.version, updated_at=now, traits=state.traits, relationship=relationship,
            affinity=state.affinity, persistence=state.persistence, model_affect=state.model_affect,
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
        if event.requires_appraisal and (not event.evaluated or event.perceived_threat is None):
            # No invented affect if the reviewer confirmed only the event.
            return self._next(state, state.updated_at, relation, dict(state.affect), event.event_id)
        if event.kind == "overnight":
            # One explicit chapter transition, independent of the real time spent offline.
            if state.model_affect and not event.overnight_rest:
                return self._next(state, state.updated_at, relation, dict(state.affect), event.event_id)
            k = DATES.recovery * (1 - state.persistence)
            affect = {name: v + k * (self.config.affect[name] - v) for name, v in state.affect.items()}
            if state.model_affect:
                # One night's relief is not new evidence about a partner. Keep
                # trust, concerns and unfinished events. Even an initial maximum
                # persistence can soften by the following visit.
                rested = self._next(state, state.updated_at, relation, affect, event.event_id)
                return rested.model_copy(update={"persistence": state.persistence * (1 - DATES.recovery)})
            for name in ("cognitive_jealousy", "emotional_jealousy"):
                relation[name] += k * .5 * (self.config.relationship[name] - relation[name])
            if not state.model_affect and relation["trust"] <= DATES.edge:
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
        if event.kind == "apology" and event.repairs_threat is False:
            # A different apology can be reassuring without resolving a rival.
            repair = 0.
        # New appraisals separate a change in reliability from felt relief.
        # An apology can acknowledge harm but cannot by itself prove follow-through.
        if confirmed and event.reliability is not None:
            change = event.reliability / 9
            if event.kind in ("breach", "betrayal"):
                # Do not let a positive appraisal of candour cancel the independently
                # verified conduct. Magnitude still comes from this model appraisal.
                change = min(0., change)
                if event.kind == "betrayal" and not change:
                    change = min(0., event.goal_congruence)
                    if event.perceived_threat is not None:
                        change = min(change, -event.perceived_threat)
            if event.kind in ("apology", "promise"):
                change = 0.
            relation["trust"] = _clip(relation["trust"] + g.trust * evidence * change)
        elif confirmed:
            # Replay pre-episode saves without reinterpreting old decisions.
            delta = {"betrayal": -.31, "recall": .055, "apology": .025}.get(event.kind, 0.)
            if event.evaluated:
                # Evidence places a ceiling on trust impact, subjective appraisal
                # determines its magnitude. Unconfirmed perceptions cannot move trust.
                delta *= .4 + .6 * evidence
            relation["trust"] = _clip(relation["trust"] + delta)
        if confirmed and event.reliability is None and event.kind in ("breach", "fulfillment"):
            # Subjective relief at hearing an admission is not evidence of
            # reliability. Repair has its own linked event. Keep the full
            # model affect below, including relief and mixed emotions.
            reliability = -loss if event.kind == "breach" else positive - loss
            relation["trust"] = _clip(relation["trust"] + g.trust * reliability)

        # Ambiguous threats can prompt a question. They cannot establish a breach.
        uncertainty = event.relationship_relevance * event.intensity * (1 - event.certainty)
        threat = {"none": 0.0, "uncertain": uncertainty,
                  "confirmed": loss if confirmed else uncertainty}[event.relation_threat]
        if event.evaluated and event.perceived_threat is not None:
            # A belief can produce worry, never a confirmed accusation.
            threat = event.perceived_threat * event.intensity * event.relationship_relevance
        jc = _clip(relation["cognitive_jealousy"] + g.cognitive * trait * threat - g.clear * repair)
        mix = threat * (g.direct_threat + (1 - g.direct_threat) * jc)
        je = _clip(relation["emotional_jealousy"] + g.emotional * mix - g.relief * repair)
        relation.update(cognitive_jealousy=jc, emotional_jealousy=je)
        if event.feeling is not None:
            # No event-to-emotion table. Two readings of the same event may
            # even have opposite signs. Integrate bounded, replayable impulses.
            feeling = event.feeling
            affect = dict(state.affect)
            step = g.max_affect_delta * event.intensity / 9
            for axis in ("joy", "anger", "sadness", "anxiety", "calmness", "relief"):
                affect[axis] = _move(affect[axis], step * getattr(feeling, axis))
            affect["positive_affect"] = _move(affect["positive_affect"], step * feeling.joy)
            distress = (feeling.anger + feeling.anxiety + feeling.sadness) / 3
            affect["negative_affect"] = _move(affect["negative_affect"], step * distress)
            updated = self._next(state, state.updated_at, relation, affect, event.event_id)
            # One physically witnessed opportunity per visit, separate from trust.
            affinity = state.affinity + (feeling.closeness / 180 if event.beside else 0)
            # A flat reading cannot refresh yesterday's emotion. A new
            # appraisal can displace it in proportion to its own intensity.
            persistence = state.persistence
            if feeling.persistence is not None and event.intensity and affect != state.affect:
                persistence = max(feeling.persistence / 9, persistence * (1 - event.intensity))
            return updated.model_copy(update=dict(affinity=_clip(affinity), model_affect=True,
                                                   persistence=persistence))
        if state.model_affect:
            # A later execution receipt can establish an objective fact,
            # but it contains no new first-person emotional reading.
            return self._next(state, state.updated_at, relation, dict(state.affect), event.event_id)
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
