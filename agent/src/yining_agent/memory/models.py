"""Typed storage contract. Names of object and memory IDs are opaque to the model."""

from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Protocol, Sequence

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

CONFIG = Path(__file__).resolve().parents[4] / "config"
Unit = Annotated[float, Field(ge=0, le=1)]
Identifier = Annotated[str, Field(pattern=r"^[\w:.-]{1,128}$")]
Mode = Literal["NoMemory", "NaiveMemory", "StructuredMemory", "FullSystem"]


class Clock(Protocol):
    def __call__(self) -> datetime: ...


class EmbeddingProvider(Protocol):
    """Only use with a trusted, explicitly selected provider. No on-disk cache."""

    def embed(self, text: str) -> Sequence[float]: ...


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)


class Weights(StrictModel):
    relevance: Unit
    recency: Unit
    importance: Unit


class MemoryPolicy(StrictModel):
    version: Literal[1]
    top_k: int = Field(ge=1, le=32)
    max_context_bytes: int = Field(ge=256, le=65536)
    temporary_seconds: int = Field(gt=0, le=86400)
    recency_tau_seconds: float = Field(gt=0)
    weights: Weights
    values: dict[str, list[str]]
    aliases: dict[str, str]

    @model_validator(mode="after")
    def validate_policy(self) -> "MemoryPolicy":
        if abs(sum(self.weights.model_dump().values()) - 1) > 1e-6:
            raise ValueError("Retrieval weights must sum to one")
        values = [value for group in self.values.values() for value in group]
        if len(values) != len(set(values)) or not set(self.aliases.values()) <= set(values):
            raise ValueError("Canonical values must be unique and aliases must resolve")
        return self


POLICY = MemoryPolicy.model_validate_json((CONFIG / "memory_policy.json").read_bytes())


class Statement(StrictModel):
    operation: Literal["ADD", "MERGE", "UPDATE", "CORRECT", "EXPIRE", "DELETE",
                       "NO_OP", "CLARIFY"] = "NO_OP"
    key: str = ""
    value: str = ""
    temporary: bool = False


class ObservedEvent(StrictModel):
    event_id: Identifier
    action_id: Identifier
    actor: Identifier
    target_id: Identifier
    action: Identifier
    participants: list[Identifier]
    world_revision: int = Field(ge=0)
    timestamp: AwareDatetime
    result: Literal["succeeded"] = "succeeded"
    source_kind: Identifier


Signed = Annotated[int, Field(ge=-9, le=9)]


class Feeling(StrictModel):
    """Model-proposed changes, never direct writes to the player's save."""
    joy: Signed
    anger: Signed
    sadness: Signed
    anxiety: Signed
    calmness: Signed
    persistence: int | None = Field(ge=0, le=9)
    closeness: Signed
    relief: Signed = 0


class Perspective(StrictModel):
    """Model appraisal, never testimony or permission to act."""
    feeling: Feeling | None = None
    beside: bool = False
    # Optional direct quotation, bound to an independently verified event.
    excerpt: str = Field(default="", max_length=96)
    relevance: Unit
    valence: float = Field(ge=-1, le=1)
    certainty: Unit
    agency: Unit
    coping: Unit
    intensity: Unit
    threat: Unit
    reserve: Unit
    belief: str = Field(max_length=90)
    goal: str = Field(max_length=90)
    open_question: str = Field(max_length=90)
    page_choice: Literal["none", "keep", "revise"]
    date: int = Field(ge=0)
    # Optional for existing saves. Evidence and subjective effects stay separate.
    reliability: Signed | None = None
    # A new apology can relieve jealousy only for a verified third-party event.
    # None preserves the semantics of older appraisals during a full replay.
    repairs_threat: bool | None = None
    initiative: str = Field(default="", max_length=90)
    plan_execution: str = Field(default="", max_length=96)
    opportunity: str = Field(default="", max_length=80)
    deadline: int = Field(default=0, ge=0)
    delivered: bool = False
    task_ref: str = Field(default="", max_length=128)
    progress: Literal["none", "propose", "pursue", "defer", "drop"] = "none"


class ReportSubject(StrictModel):
    """Exact subject from a consented statement, never a resolved real identity."""
    owner: str = Field(min_length=1, max_length=20)
    preference: str = Field(default="", max_length=32)


class Binding(StrictModel):
    """One version of an attributed property. Identifiers never leave the store."""
    entity: Identifier
    slot: Identifier
    subject: str = Field(min_length=1, max_length=40)
    attribute: str = Field(min_length=1, max_length=40)
    literal: str = Field(min_length=1, max_length=96)
    until: int | None = Field(default=None, ge=0)


class Source(StrictModel):
    kind: Identifier
    reference: Identifier
    session: Identifier
    turn: Identifier


class Entry(StrictModel):
    """Semantic coordinates, independent of original quotes and presentation text."""
    subject_id: Identifier
    category: Literal["preference", "attribute", "observation", "relationship", "reflection", "hypothesis"]
    attribute: str = Field(min_length=1, max_length=128)
    value: str = Field(min_length=1, max_length=128)
    source: Source


class MemoryRecord(StrictModel):
    entry: Entry | None = None
    binding: Binding | None = None
    day: int = Field(default=0, ge=0)
    linked: bool = False
    event_quote: str = Field(default="", max_length=96, repr=False)
    report: ReportSubject | None = None
    perspective: Perspective | None = None
    id: Identifier
    profile_id: Identifier
    kind: Literal["preference", "episode", "relationship", "hypothesis", "note", "reflection"]
    key: Identifier
    value: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=300)
    source_kind: Identifier
    source_ref: Identifier
    session_id: Identifier
    turn_id: Identifier
    created_at: AwareDatetime
    updated_at: AwareDatetime
    valid_from: AwareDatetime
    expires_at: AwareDatetime | None = None
    status: Literal["active", "expired", "superseded", "corrected", "unconfirmed"] = "active"
    confidence: Unit
    supersedes_id: Identifier | None = None
    related_event_ids: list[Identifier] = Field(default_factory=list)
    object_ids: list[Identifier] = Field(default_factory=list)
    importance: Unit
    schema_version: Literal[1, 2] = 2
    observation: ObservedEvent | None = None

    @property
    def is_statement(self) -> bool:
        """A recorded utterance cannot establish an underlying relationship event."""
        return self.kind == "relationship" and self.value == "statement"

    def testimony(self, impression: Perspective | None, *, consent: bool) -> str:
        """Older saves attached the same turn's evidence to its reflection."""
        if not consent or self.kind != "relationship":
            return ""
        if self.is_statement:
            return self.event_quote
        return self.event_quote or (impression.excerpt if impression else "")

    @model_validator(mode="after")
    def project_entry(self):
        if self.event_quote and (self.kind != "relationship" or not self.linked
                                 or self.source_kind != "attributed_user_statement"):
            raise ValueError("invalid_event_source")
        # v1 stored a note's source quotation in value. Never treat that quote
        # as the property value. Project old and new writers identically.
        owner = self.binding.entity if self.binding else "player"
        if self.kind == "episode" and self.object_ids:
            owner = self.object_ids[0]
        elif self.kind == "reflection":
            owner = "yining"
        elif self.kind == "note" and not self.binding:
            owner = self.id  # legacy ownership unknown
        category = {"episode": "observation", "note": "attribute"}.get(self.kind, self.kind)
        prop = self.binding.attribute if self.binding else self.key
        entry = Entry(subject_id=owner, category=category,
                      attribute=self.key if self.kind == "preference" else prop,
                      value=self.binding.literal if self.binding else self.value,
                      source=Source(kind=self.source_kind, reference=self.source_ref,
                                    session=self.session_id, turn=self.turn_id))
        if self.entry and self.entry != entry:
            raise ValueError("inconsistent_memory_entry")
        object.__setattr__(self, "entry", entry)
        return self
