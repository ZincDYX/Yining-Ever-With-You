"""Evaluate an entire player-reported occurrence, without separately granting fragments."""
from typing import Literal

from pydantic import Field, StrictInt, ValidationInfo, model_validator

from .adjudication import COMMON_CHECKS, EVENT_CHECKS, INPUT_POLICY, InputAudit
from .memory.continuations import ReportFragment, original_pair
from .memory.facts import Claim
from .memory.subjects import bound_to


INSTRUCTION = """
你獨立判斷本輪事件與情緒。candidate.facts 是同一段敘述的候選索引，不能把省略主語的後半句單獨當作事實。
先核對兩個值和摘要是否符合 player。只有兩句明確是同一位玩家親身做的同一件事，後句只是同一次經歷的細節或結果，
且原話兩句都能完整保存時，occurrence 填 player_report。換人、轉述、問題、不同事件、伴侶關係、計畫、改變、誤歸或歧義填 reject。
按原話分句順序填 lead 和 detail 的 u 編號。禁止輸出事實索引或其他授權。其餘心理及事件欄位仍要獨立核對。
{"event":"none","occurrence":"reject","lead":"","detail":"","coverage":true,"mind":true,"action":false}
"""
PROMPT = INPUT_POLICY + INSTRUCTION + EVENT_CHECKS + COMMON_CHECKS


def coordinates(view):
    facts = view["candidate"].get("facts")
    units = view["source_units"]
    text = view["player"]
    if (not isinstance(facts, list) or len(facts) != 2 or len(units) != 2
            or view["candidate"].get("action") != "none"):
        return None
    first, second = units
    if not original_pair(units, ((first, second, "我"),), text) or not bound_to("我", units[first]):
        return None
    refs = {}
    for i, candidate in enumerate(facts):
        try:
            claim = Claim(**candidate)
        except TypeError:
            return None
        if not all(isinstance(v, str) for v in claim):
            return None
        matches = [ref for ref in units if ReportFragment.resolve(claim, ref, units, text)]
        if len(matches) != 1:
            return None
        refs[str(i)] = matches[0]
    return refs if set(refs.values()) == set(units) else None


class OccurrenceAudit(InputAudit):
    approved: list[StrictInt] = Field(default_factory=list, max_length=5)
    occurrence: Literal["reject", "player_report"]
    lead: str = Field(default="", max_length=8)
    detail: str = Field(default="", max_length=8)

    @model_validator(mode="after")
    def bind_occurrence(self, info: ValidationInfo):
        if (self.approved or self.spans or self.citations or self.antecedents or self.direct
                or self.whole_source or self.subjects or self.temporary or self.retractions or self.continuations):
            raise ValueError("conflicting approval formats")
        if (self.occurrence != "player_report" or self.event != "none" or self.action or self.omission
                or not self.coverage or not info.context):
            return self
        refs = coordinates(info.context)
        if not refs or [self.lead, self.detail] != list(info.context["source_units"]):
            return self
        # The existing source/occurrence consensus still has to bind this
        # pair. No secondary detail can be accepted on its own.
        self.continuations = ((self.lead, self.detail, "我"),)
        self.approved = [0, 1]
        self.direct = [0, 1]
        self.subjects = {"0": "我", "1": "我"}
        self.citations = refs
        self.antecedents = {i: self.lead for i, ref in refs.items() if ref == self.detail}
        return self
