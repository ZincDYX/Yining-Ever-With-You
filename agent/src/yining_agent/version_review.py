"""Bind a single version change to its predecessor, never to an array offset."""
from typing import Literal

from pydantic import Field, StrictInt, ValidationInfo, model_validator

from .adjudication import COMMON_CHECKS, EVENT_CHECKS, INPUT_POLICY, InputAudit
from .contracts import Data
from .memory.anchors import folded, locate
from .memory.facts import Claim
from .memory.proofs import needs_sentence_proof, source_units
from .memory.subjects import bound_to


INSTRUCTION = """
這次只有一個可能的版本變更。你只審玩家的輸入和可寫入的資訊，根據原話獨立判斷事件。輸出格式為
{"event":"none","change":{"status":"decline"},"coverage":true,"mind":true,"action":false,"preference_request":"unknown"}
僅用具名的 change 來表達變更決定，不輸出索引、分句編號或其他授權欄位。
核對 player 整句、candidate.facts 裡的候選項及 evidence 裡的上一版。只在原文明確、唯一地改變同一人的同一屬性、
確定是長期更新時，回 change={"status":"replace","previous":"舊版的e編號","owner":"主語原文","value":"新值原文"}。
引語、否定、猜測、假設、限時、推翻錯誤舊說法、同名歧義、不同主語或不同屬性，回 change={"status":"decline"}。
只改變一項即使有交代原因也只核對一次。其餘事件、情緒、動作和遺漏仍然要獨立檢查。
"""


PROMPT = INPUT_POLICY + INSTRUCTION + EVENT_CHECKS + COMMON_CHECKS


def eligible(candidate, packet):
    facts = candidate.get("facts")
    if not isinstance(facts, list) or len(facts) != 1 or not isinstance(facts[0], dict):
        return False
    try:
        claim = Claim(**facts[0])
    except TypeError:
        return False
    if not all(isinstance(v, str) for v in claim):
        return False
    text = packet["player"]
    if (claim.operation != "update" or not claim.previous or claim.domain not in ("attribute", "drink", "book", "music")
            or candidate.get("action") != "none" or not claim.value or not claim.subject or len(text) > 160):
        return False
    row = packet["evidence"].get(claim.previous)
    if not row or row.get("status") != "active" or row.get("temporary") or not row.get("value"):
        return False
    owner = locate(claim.subject, text)
    literal = locate(claim.value, text)
    if (not owner or not literal or folded(text).count(folded(literal)) != 1
            or folded(row.get("subject", "")) != folded(owner)):
        return False
    clauses = source_units(text)
    if len(clauses) == 1:
        return bool(bound_to(owner, text))
    return needs_sentence_proof([claim], text)


class Change(Data):
    status: Literal["replace", "decline"]
    previous: str = Field(default="", max_length=40)
    owner: str = Field(default="", max_length=40)
    value: str = Field(default="", max_length=96)


class ChangeAudit(InputAudit):
    approved: list[StrictInt] = Field(default_factory=list, max_length=5)
    change: Change = Field(exclude=True, repr=False)

    @model_validator(mode="after")
    def bind_change(self, info: ValidationInfo):
        fields = self.change
        # An inconsistent combination of contracts grants nothing. A
        # disagreeing vote is not a valid reason to infer a different index.
        if (self.approved or self.spans or self.citations or self.antecedents or self.direct
                or self.whole_source or self.subjects or self.temporary or self.retractions):
            raise ValueError("conflicting approval formats")
        if fields.status != "replace" or not self.coverage or self.omission or self.event != "none" or self.action:
            return self
        view = info.context
        if not view or len(view.get("candidate", {}).get("facts", [])) != 1:
            raise ValueError("missing version context")
        candidate, = view["candidate"]["facts"]
        text = view["player"]
        owner = locate(fields.owner, text)
        value = locate(fields.value, text)
        if (not owner or not value or owner != locate(candidate["subject"], text)
                or value != locate(candidate["value"], text) or fields.previous != candidate["previous"]):
            return self
        self.approved = [0]
        self.direct = [0] if owner == "我" else []
        self.subjects = {"0": owner}
        self.whole_source = True
        return self
