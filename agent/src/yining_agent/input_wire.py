"""Closed transport shapes for independent input reviews.

Only selected when a provider supports JSON schema. The projected object is
still passed to the original audit with its original context. Each addition
requires its own explicit vote. The wire cannot infer one from another.
"""
from functools import lru_cache
from typing import Literal

from pydantic import Field, StrictBool, StrictInt, create_model

from . import adjudication
from .adjudication import InputAudit, Observation, PromiseWindow
from .contracts import Data
from .memory.anchors import locate
from .memory.continuations import original_pair
from .memory.facts import PROPERTIES, REPORTS, Claim, new_claim
from .memory.proofs import source_units
from .memory.recovery import local_units
from .memory.subjects import OWNER_SCOPE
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

    def project(self, view=None):
        return self.model_dump(exclude_unset=True)


class ChangeWire(_Review):
    change: Change


class OccurrenceWire(_Review):
    occurrence: Literal["reject", "player_report"]
    lead: str = Field(default="", max_length=8)
    detail: str = Field(default="", max_length=8)


class EmptyWire(_Review):
    approved: list[StrictInt] = Field(max_length=0)


ADDITIONS = """
只審本輪 player。依 schema 每欄必填，用空值表示不適用。戀愛關係事件不另作普通偏好。
f0、f1 等分別對應 candidate.facts 從 0 起的固定索引，與分句順序無關。每項獨立核對屬性、值、主人和時效。
直接肯定的新資料 status=add。僅短期有效選 temporary，temporary 欄逐字摘錄同時包含時效和該值的連續原話，其餘填空字串。
否定、假設、轉述引語、替人選擇、修改舊資料、主體不符或不確定填 reject，字串留空，direct=false。不要另輸出索引陣列。
owner 逐字摘錄完整主人，只有玩家直接陳述本人的資料才填 direct=true。citation 填包含完整值和主人的 source_units 編號。
若逗號後省略同一人的主詞且毫無歧義，citation 仍填值所在的後句編號，antecedent 填明寫主人的緊鄰前句編號。其餘 antecedent 填空字串。
experience 和 proposal 僅核准能獨立理解的單一原文分句，antecedent 和 temporary 留空。
experience 核對當事人、已發生的生活經歷及結果。value 是該分句中的主題原詞，attribute 是檢索摘要，不能添寫細節。假設、轉述引語、請求、未實現的計畫不核准。
proposal 僅限玩家此刻直接邀請以寧未來一起參與某項明確活動，可用問句。即使省略主語也填 owner「我」、direct=true，citation 填邀請的分句。event=none，不授權當下動作。拒絕追問、個人計畫、轉述、假設、當下操作。提議不代表已接受或履行。
"""


class Vote(Data):
    status: Literal["add", "temporary", "reject"]
    owner: str = Field(max_length=40)
    citation: str = Field(max_length=8)
    direct: StrictBool
    antecedent: str = Field(max_length=8)
    temporary: str = Field(max_length=600)

    def valid(self, claim, text, units):
        if (self.status == "reject" or not self.owner or self.direct != (self.owner == "我")
                or self.citation not in units or self.antecedent and self.antecedent not in units):
            return False
        if claim.domain in REPORTS and (self.status != "add" or self.antecedent):
            return False
        if self.status == "add":
            return not self.temporary and claim.operation == "add"
        # A malformed limit must never silently turn into a permanent write.
        quote = locate(self.temporary, text)
        clause = units[self.citation]
        value = locate(claim.value, clause)
        return (bool(value) and len(quote) > len(value) and text.count(quote) == text.count(clause) == 1
                and quote.count(value) == clause.count(value) == 1
                and text.index(quote) + quote.index(value) == text.index(clause) + clause.index(value))


def _needs_continuation(claims, units, text):
    """Preserve the original two-clause contract for a possibly dependent report."""
    for claim in claims:
        if claim.domain != "experience":
            continue
        refs = local_units(units, claim.subject, claim.value)
        if len(refs) != 1:
            return True
        lead = refs[0]
        detail = f"u{int(lead[1:]) + 1}"
        if (original_pair(units, ((lead, detail, claim.subject),), text)
                and not any(detail in local_units(units, other.subject, other.value) for other in claims)):
            return True
    return False


def _additions(view):
    candidate = view.get("candidate")
    facts = candidate.get("facts") if isinstance(candidate, dict) else None
    text = view.get("player")
    if (not isinstance(facts, list) or not 1 <= len(facts) <= 5 or not isinstance(text, str)
            or not view.get("source_units") or view["source_units"] != source_units(text)):
        return ()
    try:
        claims = tuple(Claim(**item) for item in facts)
    except TypeError:
        return ()
    if not all(new_claim(c) and c.domain in PROPERTIES + REPORTS for c in claims):
        return ()
    if _needs_continuation(claims, view["source_units"], text):
        return ()
    return claims


class _Additions(_Review):
    def project(self, view):
        claims = _additions(view)
        keys = {f"f{i}" for i in range(len(claims))}
        if not claims or keys != type(self).model_fields.keys() - _Review.model_fields.keys():
            raise ValueError("claim_context")
        data = self.model_dump(exclude_unset=True, exclude=keys)
        data.update(approved=[], direct=[], subjects={}, citations={}, antecedents={}, temporary={})
        failures = {}
        for index, claim in enumerate(claims):
            vote = getattr(self, f"f{index}")
            if not vote.valid(claim, view["player"], view["source_units"]):
                # Only a positive addition with broken proof can be independently
                # re-read. Neither a veto nor a time limit permits a durable retry.
                recoverable = vote.status == "add" and not vote.temporary and claim.domain != "proposal"
                failures[index] = "incomplete" if recoverable else "denied"
                continue
            key = str(index)
            data["approved"].append(index)
            data["subjects"][key] = vote.owner
            data["citations"][key] = vote.citation
            if vote.direct:
                data["direct"].append(index)
            if vote.antecedent:
                data["antecedents"][key] = vote.antecedent
            if vote.temporary:
                data["temporary"][key] = vote.temporary
        result = InputAudit.model_validate(data, context=view)
        result._addition_failures = failures
        return result


@lru_cache(maxsize=5)
def _shape(size):
    # Cache only arity. No player text, profile keys or source labels in a schema.
    return create_model(f"AdditionReview{size}", __base__=_Additions,
                        **{f"f{i}": (Vote, ...) for i in range(size)})


def wire_for(schema, view):
    """Never project a general claims audit onto an empty or named vote."""
    if schema is ChangeAudit:
        return ChangeWire
    if schema is OccurrenceAudit:
        return OccurrenceWire
    candidate = view.get("candidate")
    if schema is InputAudit and isinstance(candidate, dict) and candidate.get("facts") == []:
        return EmptyWire
    if schema is InputAudit and (claims := _additions(view)):
        return _shape(len(claims))
    return None


def contract(schema, view, message):
    """Do not impose indexed votes on recovery, whole-source or report reviews."""
    wire = wire_for(schema, view)
    if wire is None:
        return None, message
    if issubclass(wire, _Additions):
        if message not in (adjudication.INPUT, adjudication.INPUT + OWNER_SCOPE):
            return None, message
        message = (adjudication.INPUT_POLICY + adjudication.EVENT_CHECKS + adjudication.COMMON_CHECKS
                   + OWNER_SCOPE + ADDITIONS)
    return wire, message + INPUT_FORMAT
