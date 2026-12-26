"""Versioned, finite, closed JSON data exchanged with Unity and the planner."""

from pathlib import Path
from typing import Annotated, Literal
from typing_extensions import Self
from pydantic import (AwareDatetime, BaseModel, ConfigDict, Field,
                      StringConstraints, model_validator)

ROOT = Path(__file__).resolve().parents[3]
Id = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
Unit = Annotated[float, Field(ge=0, le=1)]
Vector = Annotated[list[float], Field(min_length=3, max_length=3)]
Verb = Literal["inspect", "look_at", "point_at", "toggle"]
Status = Literal["accepted", "running", "succeeded", "failed", "cancelled", "timed_out"]


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Identity(Data):
    id: Id
    name: Literal["沈以寧"]
    name_en: str
    origin: Literal["Taiwan"]
    gender: Literal["female"]
    adult: Literal[True]
    age: Annotated[int, Field(ge=18)] | None
    hometown: str | None
    occupation: str | None
    relationship_role: Literal["romantic_partner"]


class Language(Data):
    locale: Literal["zh-TW"]
    script: Literal["Traditional Chinese"]
    style: Text


class Character(Data):
    identity: Identity
    language: Language
    interests: list[Text]
    goals: list[Text]
    boundaries: list[Text]


class Scenario(Data):
    id: Id
    established_relationship: bool
    first_home_visit: bool
    relationship_duration: str | None
    player_gender: str
    canonical_backstory: list[Text]
    room_status: str


class Item(Data):
    id: Id
    name: Text
    category: Id
    aliases: list[Text]
    actions: list[Verb]


class RoomDetail(Data):
    name: Text
    aliases: list[Text] = Field(default_factory=list)
    background: Text
    keepsake: Text | None = None


class Catalog(Data):
    fixture: bool
    items: list[Item]
    details: dict[Id, RoomDetail] = Field(default_factory=dict)

    @model_validator(mode="after")
    def distinct_objects(self) -> Self:
        if set(self.details).intersection(item.id for item in self.items):
            raise ValueError("a room detail must not shadow an actionable object")
        return self


class ActionSettings(Data):
    allowed: list[Verb]
    timeout_seconds: float = Field(gt=0, le=30)
    approach_timeout_seconds: float = Field(default=18, gt=0, le=30)
    max_steps: int = Field(ge=1, le=2)


class Behavior(Data):
    point_ttl_seconds: float = Field(gt=0, le=20)
    provider_timeout_seconds: float = Field(gt=0, le=15)
    turn_timeout_seconds: float = Field(gt=15, le=240)
    max_target_distance_m: float = Field(gt=0, le=10)
    temperature: float = Field(ge=0, le=2)


def config(name, schema):
    return schema.model_validate_json((ROOT / "config" / f"{name}.json").read_bytes())


PERSONA = config("character", Character)
SCENE = config("scenario", Scenario)
ROOM = config("objects", Catalog)
CATALOG = {o.id: o for o in ROOM.items}
ACTIONS = config("actions", ActionSettings)
RULES = config("behavior", Behavior)


class WorldObject(Data):
    id: Id
    name: Text
    actions: list[Id] = Field(max_length=32)
    state: Id = "available"
    visible: bool = True
    reachable: bool = True
    active: bool = False
    position: Vector


class Senses(Data):
    """Measured by the client. No free text or claims about player intentions."""
    focus: Id | Literal[""] = ""
    held: Id | Literal[""] = ""
    partner_held: Id | Literal[""] = ""
    handed: Id | Literal[""] = ""
    dwell: float = Field(default=0, ge=0, le=3600)
    revisits: int = Field(default=0, ge=0, le=999)
    idle: float = Field(default=0, ge=0, le=3600)
    distance: float = Field(default=0, ge=0, le=100)
    motion: float = Field(default=0, ge=-100, le=100)
    page: int = Field(default=0, ge=0, le=3)
    flips: int = Field(default=0, ge=0, le=999)
    interrupted: bool = False
    room: bool = False
    arrival: bool = False
    seat: Literal["standing", "bed", "chair"] = "standing"
    posture: Literal["standing", "bed", "walking"] = "standing"
    together: float = Field(default=0, ge=0, le=3600)
    travel: Literal["idle", "following", "arrived", "blocked"] = "idle"


class WorldSnapshot(Data):
    senses: Senses | None = None
    revision: int = Field(ge=0)
    player_position: Vector
    character_position: Vector
    pointed_object_id: Id | Literal[""] | None = None
    pointed_at: AwareDatetime | None = None
    capabilities: list[Id] = Field(max_length=32)
    objects: list[WorldObject] = Field(max_length=64)

    @model_validator(mode="after")
    def unique_targets(self) -> Self:
        if len({o.id for o in self.objects}) != len(self.objects):
            raise ValueError("duplicate object")
        s = self.senses
        if s:
            ids = {o.id for o in self.objects}
            if any(item and item not in ids for item in (s.held, s.partner_held, s.handed)):
                raise ValueError("unknown held object")
            if s.held and s.held == s.partner_held or s.handed and s.handed != s.partner_held:
                raise ValueError("inconsistent possession")
        return self


class TurnInput(Data):
    text: Text
    source: Literal["text", "asr", "gaze", "point", "ambient"]
    confidence: Unit | None = None
    timestamp: AwareDatetime | None = None


class Session(Data):
    profile_id: Id
    session_id: Id


class TurnRequest(Session):
    date_number: int = Field(default=0, ge=0)
    protocol_version: Literal["1.0"]
    request_id: Id
    turn_id: Id
    input: TurnInput
    world: WorldSnapshot


class Presentation(Session):
    turn_id: Id
    complete: bool
    characters: int = Field(ge=0, le=600)


class Expression(Data):
    preset: Literal["neutral", "happy", "angry", "relaxed", "sad", "surprised"]
    weight: Unit
    transition_seconds: float = Field(ge=0, le=4)


class SpeechStyle(Data):
    locale: Literal["zh-TW"] = "zh-TW"
    tone: Id
    rate: float = Field(ge=0.5, le=2)
    pitch: float = Field(default=1, ge=0.5, le=2)
    volume: Unit = 1


class Gaze(Data):
    kind: Literal["player", "away", "object"]
    target_id: Id | None = None


class Intent(Data):
    type: Verb
    target_id: Id


class Proposal(Data):
    speech_before: Text
    actions: list[Intent] = Field(max_length=2)
    memory_refs: list[Id] = Field(max_length=8)


class PlannedAction(Intent):
    action_id: Id
    timeout_seconds: float = Field(gt=0, le=30)


class TurnPlan(Data):
    movement: Literal["stay", "follow", "approach", "bed"] = "stay"
    initiative: Literal["wait", "watch", "offer", "speak"] = "speak"
    protocol_version: Literal["1.0"] = "1.0"
    turn_id: Id
    plan_id: Id
    provider: str
    confirmed_input: bool = False
    world_revision: int
    expression: Expression
    gesture: Literal["none", "nod", "wave", "headtilt", "talk"]
    gaze: Gaze
    speech_style: SpeechStyle
    actions: list[PlannedAction]
    speech_before: str = Field(max_length=600)
    memory_refs: list[Id]
    follow_up_policy: Literal["on_result", "none"]


class Observation(Data):
    event_id: Id
    actor: Literal["yining"]
    target_id: Id
    action: Verb
    participants: list[Literal["player", "yining"]] = Field(min_length=1, max_length=2)
    active: bool = False


class ActionResult(Session):
    protocol_version: Literal["1.0"]
    turn_id: Id
    plan_id: Id
    action_id: Id
    status: Status
    world_revision: int = Field(ge=0)
    reason_code: Id | Literal[""] | None = ""
    observed_events: list[Observation] = Field(default_factory=list, max_length=1)
    duration_ms: int = Field(ge=0, le=3600000)


class Receipt(Data):
    status: Status
    speech_after: str = ""
    reconciled: bool = False


class SpeechRequest(Data):
    speech_id: Id
    turn_id: Id
    text: Text
    voice_profile: Id
    prosody: SpeechStyle


class ASRResult(Data):
    text: Text
    locale: str
    confidence: Unit | None = None
    start: AwareDatetime
    end: AwareDatetime


class SpeechPlaybackEvent(Data):
    speech_id: Id
    turn_id: Id
    kind: Literal["started", "viseme", "ended", "cancelled", "error"]
    audio_time: float = Field(ge=0)
    viseme: str = ""
