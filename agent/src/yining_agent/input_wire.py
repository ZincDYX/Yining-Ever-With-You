"""Closed transport shapes for input reviews with no per-index authorizations.

Only selected when a provider supports JSON schema. The projected object is
still passed to the original audit with its original context. In particular,
the wire never computes approved indices, binds an owner or accepts a quote.
"""
from typing import Literal

from pydantic import Field, StrictBool, StrictInt

from .adjudication import InputAudit, Observation, PromiseWindow
from .occurrence_review import OccurrenceAudit
from .version_review import Change, ChangeAudit


INPUT_FORMAT = """
依固定 JSON schema 回覆，證據門檻不變。無關字串填空，無關陣列填 []。
無事件填 none，agent、recipient 未明填 unclear。無感情指向填 none，無新增風險 threat_review 填 null。
未提承諾時間或選物要求各填 unknown，未邀請填 unspecified。房間事件用 recall、forgot、mistake。
"""


class _Review(Observation):
    """Shared non-approval fields, including interpersonal and scene evidence."""

    coverage: StrictBool
    mind: StrictBool
    action: StrictBool
    omission: str = Field(default="", max_length=600)
    preference_request: Literal["choose", "decline", "character", "recall", "unknown"] = "unknown"
    room_question: str = Field(default="", max_length=80)
    promise_window: PromiseWindow = "unknown"
    promise_target: str = Field(default="", max_length=64)
    invitation: Literal["open", "space", "unspecified"] = "unspecified"
    # The domain model intentionally excludes this from serialized traces.
    # It must reach the local verifier first, just like an ordinary quote.
    invitation_quote: str = Field(default="", max_length=180, repr=False)

    def project(self):
        return self.model_dump(exclude_unset=True)


class ChangeWire(_Review):
    change: Change


class OccurrenceWire(_Review):
    occurrence: Literal["reject", "player_report"]
    lead: str = Field(default="", max_length=8)
    detail: str = Field(default="", max_length=8)


class EmptyWire(_Review):
    approved: list[StrictInt] = Field(max_length=0)


def wire_for(schema, view):
    """Never project a general claims audit onto an empty or named vote."""
    if schema is ChangeAudit:
        return ChangeWire
    if schema is OccurrenceAudit:
        return OccurrenceWire
    candidate = view.get("candidate")
    if schema is InputAudit and isinstance(candidate, dict) and candidate.get("facts") == []:
        return EmptyWire
    return None
