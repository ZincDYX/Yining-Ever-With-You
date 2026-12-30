"""Normalized engineering parameters for a fictional character, not clinical scores."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, model_validator

from ..memory.models import CONFIG, Feeling, Identifier, StrictModel, Unit

_TRAITS = {"attachment_anxiety", "attachment_avoidance"}
_RELATIONSHIP = {"trust", "cognitive_jealousy", "emotional_jealousy"}
_AFFECT = {
    "positive_affect", "negative_affect", "joy", "anger", "sadness", "anxiety",
    "fear", "frustration", "surprise", "relief", "calmness",
}
Seconds = Annotated[float, Field(gt=0, le=31536000)]


class Layers(StrictModel):
    traits: dict[str, Unit]
    relationship: dict[str, Unit]
    affect: dict[str, Unit]

    @model_validator(mode="after")
    def check_layers(self) -> "Layers":
        for name, keys in [("traits", _TRAITS), ("relationship", _RELATIONSHIP),
                           ("affect", _AFFECT)]:
            if set(getattr(self, name)) != keys:
                raise ValueError(f"unexpected_{name}_dimensions")
        return self


class TimeConstants(StrictModel):
    affect: Seconds
    cognitive_jealousy: Seconds
    emotional_jealousy: Seconds
    max_gap: Seconds
    hypothesis_lifetime: Seconds
    transition: float = Field(gt=0, le=4)


class Gains(StrictModel):
    trust: Unit
    cognitive: Unit
    clear: Unit
    emotional: Unit
    relief: Unit
    direct_threat: Unit
    positive: Unit
    negative: Unit
    anger: Unit
    sadness: Unit
    anxiety: Unit
    fear: Unit
    frustration: Unit
    surprise: Unit
    calmness: Unit
    max_affect_delta: Unit


class Thresholds(StrictModel):
    anger: Unit
    sadness: Unit
    anxiety: Unit
    joy: Unit
    relief: Unit
    surprise: Unit
    hysteresis: Unit
    direct_expression: Unit


class PsychologyConfig(Layers):
    version: Literal[1]
    provisional: bool
    time_seconds: TimeConstants
    gains: Gains
    thresholds: Thresholds


DEFAULT = PsychologyConfig.model_validate_json((CONFIG / "psychology.json").read_bytes())


class PsychologicalState(Layers):
    affinity: Unit = .5
    persistence: Unit = 0
    model_affect: bool = False
    updated_at: AwareDatetime
    version: int = 1
    source_event_ids: list[Identifier] = Field(default_factory=list)
    active_emotion: str = "neutral"


class Appraisal(StrictModel):
    overnight_rest: bool = False
    requires_appraisal: bool = False
    reliability: int | None = Field(default=None, ge=-9, le=9)
    repairs_threat: bool | None = None
    feeling: Feeling | None = None
    beside: bool = False
    # No linked assessment is different from an approved zero-risk estimate.
    perceived_threat: Unit | None = None
    evaluated: bool = False
    event_id: Identifier
    kind: Literal["impression", "promise", "breach", "fulfillment", "uncertainty", "clarification",
                  "disappointment", "shared", "surprise", "breakup", "betrayal", "attraction", "denial",
                  "apology", "recall", "forgot", "mistake", "overnight", "care", "dismissal", "disclosure"]
    source_kind: Identifier
    source_ref: Identifier
    timestamp: AwareDatetime
    session_id: Identifier
    turn_id: Identifier
    relationship_relevance: Unit
    goal_congruence: float = Field(ge=-1, le=1)
    certainty: Unit
    perceived_responsibility: Unit
    coping_potential: Unit
    relation_threat: Literal["none", "uncertain", "confirmed"]
    intensity: Unit
    evidence_refs: list[Identifier]
    status: Literal["confirmed", "unconfirmed"]


class Expression(StrictModel):
    preset: Literal["neutral", "angry", "happy", "sad", "relaxed", "surprised"]
    weight: Unit
    transition_seconds: Seconds
    strategy: str
    tone: str
    rate: float = Field(ge=0.5, le=1.5)
    gesture: Literal["none", "nod", "head_tilt", "look_away"]
    gaze: Literal["player", "away"]
