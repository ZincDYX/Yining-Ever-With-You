"""Read-only display of committed changes. Display labels never drive the agent."""

from pydantic import Field
from .models import PsychologicalState, StrictModel, Unit

AXES = (
    ("trust", "信任"), ("affinity", "親近"),
    ("emotional_jealousy", "嫉妒"), ("cognitive_jealousy", "猜疑"),
    ("joy", "喜悅"), ("calmness", "平靜"), ("anxiety", "不安"),
    ("anger", "生氣"), ("sadness", "難過"), ("relief", "釋然"),
    ("surprise", "驚訝"), ("persistence", "情緒延續"),
)
MOODS = dict(AXES, neutral="平靜")


class Gauge(StrictModel):
    key: str
    label: str
    value: Unit
    delta: float = Field(ge=-1, le=1)


class Insight(StrictModel):
    attitude: str
    events: int
    gauges: list[Gauge]
    traits: list[Gauge] = Field(default_factory=list)


def levels(state: PsychologicalState) -> dict[str, float]:
    return {**state.relationship, **state.affect, "affinity": state.affinity, "persistence": state.persistence}


def describe(state: PsychologicalState, changes: dict[str, float]) -> Insight:
    current = levels(state)
    # Label the recorded dimensions for the viewer only. Keep fleeting feelings
    # separate from long-term trust even when their directions differ.
    trust = current["trust"]
    bond = "信任你" if trust >= .7 else "還在磨合" if trust >= .45 else "有所防備"
    feeling = MOODS.get(state.active_emotion, "平靜")
    return Insight(attitude=f"{bond}  ·  此刻{feeling}", events=len(state.source_event_ids),
                   traits=[Gauge(key=k, label=label, value=state.traits[k], delta=0)
                           for k, label in (("attachment_anxiety", "依戀焦慮"), ("attachment_avoidance", "依戀迴避"))],
                   gauges=[Gauge(key=key, label=label, value=current[key], delta=round(changes.get(key, 0.), 4))
                           for key, label in AXES])
