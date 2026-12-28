"""Narrow recovery requests. They cannot mutate a different part of the interpretation."""
import json

from pydantic import ValidationError

from . import episodes


def reassess(invalid):
    def axes(fields):
        return {key: 0 for key in fields._fields}

    shape = dict(appraisal=axes(episodes.AppraisalFields), feeling=axes(episodes.AffectFields), reliability=0)
    return episodes.BOUNDARY + episodes.EXPOSURE + f"""
只重新評估以寧本輪心理變化。原始輸入、場景、已有狀態和證據都在資料中。需要修正的欄位為 {invalid}。
只輸出這三個欄位，依本輪填整數，範例零值僅示格式。不要輸出事實、台詞、動作或意圖。
{json.dumps(shape, separators=(',', ':'))}
appraisal 是相關性、利弊、確定度、責任程度、能否應對、強度、第三者威脅、掩飾。只有 valence 可用 -9..9，其餘 0..9。
依 confirmed_event（若有）評估實際衝擊。relevance 和 intensity 衡量內心的關聯與感受強度，不是表露多少。強烈的感受變化需要相稱的強度，掩飾只填 reserve。
feeling 中喜悅、憤怒、悲傷、焦慮、平靜、靠近感、釋然都是變化量 -9..9。感受增強填正數，包含難過和憤怒。
persistence 單獨表示這次情緒會持續多久的絕對程度，0..9，不是增減量，不能填負數。
reliability 為可靠性變化 -9..9。只據已發生的新證據，重述往事不得再次改變長期關係。"""


def merge_affect(raw, revision, trace):
    # Revalidate the original object including its pre-existing attribution.
    # Model-supplied replacements for non-affective fields have no authority.
    original, changes = json.loads(raw), json.loads(revision)
    if not isinstance(changes, dict) or set(changes) != set(episodes.AFFECT_KEYS):
        raise ValueError("invalid_affect")
    candidate = {**original, **changes}
    try:
        return episodes.decode(json.dumps(candidate), trace)
    except ValidationError as exc:
        # Duration is a forecast, independent of the current emotional shift.
        # Only on a failed repair, abstain on this axis and expose that to the
        # new reviewer. Never guess the sign, clamp a rating or shift a vector.
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        index = episodes.AffectFields._fields.index("persistence")
        if len(errors) != 1 or errors[0]["loc"] not in (("feeling", "persistence"), ("feeling", index)):
            raise
        values = candidate["feeling"]
        if isinstance(values, dict):
            values["persistence"] = None
        elif isinstance(values, list) and len(values) == len(episodes.AffectFields._fields):
            values[index] = None
        else:
            raise
        revised = episodes.decode(json.dumps(candidate), trace)
        trace["affect_abstained"] = ["persistence"]
        return revised


FACTS_ONLY = """
本次是補讀，僅輸出 {"who":"self","confidence":0.97,"new_facts":[]}，依 player 逐字核對主詞和值。
先讀 source_units。對每個值，先在值所在分句查找直接被描述的人或物件名詞，不能只按整段發言人判斷。
物件本身有名字或屬性時，取該分句中的物件名詞作 subject；若無直接證據，不能因前句提過某人就把物件的資料歸給那個人。
具體生活經歷用 domain=experience。subject 取當事人，value 取同分句活動或事物的原詞，attribute 概括主題與進展。不要用改寫的句子作 value。
直接邀以寧將來參與具體共同活動用 domain=proposal，subject 固定我，value 摘原文活動，attribute=共同活動提議，operation=add。不代表已確認或已執行。
只補齊本次原文的事實，保留正確的其他事實。不要填寫關係事件、行動、心理、計畫或台詞。"""


def supplement(read, raw):
    candidate = json.loads(raw)
    if not isinstance(candidate, dict):
        raise ValueError("invalid_supplement")
    if "facts" in candidate and "new_facts" in candidate and candidate["facts"] != candidate["new_facts"]:
        raise ValueError("conflicting_supplement")
    updates = dict(who=candidate.get("who"), confidence=candidate.get("confidence"),
                   facts=candidate.get("new_facts", candidate.get("facts")))
    # Ownership may be re-read only for the supplementary facts. The caller
    # retains the original decision, including every action and emotional axis.
    return episodes.Reading.model_validate({**read.model_dump(mode="json"), **updates})


def without_missing_list(raw):
    """Validate the rest of a draft without accepting a missing list as empty."""
    draft = json.loads(raw)
    if (not isinstance(draft, dict) or draft.get("facts") is not None
            or draft.get("new_facts") is not None):
        raise ValueError("conflicting_claims")
    draft.pop("new_facts", None)
    draft["facts"] = []
    return episodes.decode(json.dumps(draft), {})


def restore_list(draft, raw):
    """Recover facts only. A second pass cannot change who spoke or raise confidence."""
    patch = json.loads(raw)
    if not isinstance(patch, dict) or set(patch) not in (
            {"who", "confidence", "new_facts"}, {"who", "confidence", "facts"}):
        raise ValueError("invalid_fact_patch")
    revised = supplement(draft, raw)
    if revised.who != draft.who:
        raise ValueError("changed_speaker")
    return draft.model_copy(update=dict(facts=revised.facts, confidence=min(draft.confidence, revised.confidence)))
