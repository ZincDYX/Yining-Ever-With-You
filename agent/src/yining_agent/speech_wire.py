"""Closed output shapes for speech critics. Permission stays in SpeechAudit."""
from functools import lru_cache
import re
from typing import Literal

from pydantic import Field, create_model

from .adjudication import SpeechAudit
from .contracts import Data
from .oral import Audit
from .turn_proposal import PassiveCheck


FORMAT = """
保留以上判斷標準。輸出欄位以本次固定 JSON schema 為準，逐項獨立判斷，勿照抄示例值。
沒有引用時 life、answers 填 []。無關的 period、qualifier、execution、scene_id、scene_span 填空字串。
物品來歷優先依 life 核對。若另填 scene_id，scene_span 必須為該物件已公開的來源原文。
"""


def _layout(view):
    questions = view.get("questions") or ()
    if len(questions) > 6 or view.get("question_ids", {}) != {
            f"q{i}": question for i, question in enumerate(questions)}:
        return None
    refs = ()
    if view.get("check_voices"):
        keys = view.get("以寧草稿", {}).get("refs")
        # Only local evidence handles can become schema keys. Never include
        # arbitrary model output, player text or unrecognised identifiers.
        if (not isinstance(keys, list) or not 1 <= len(keys) <= 6 or not all(
                isinstance(k, str) and re.fullmatch(r"e[0-9]{1,4}", k)
                and k in view.get("evidence", {}) for k in keys) or len(set(keys)) != len(keys)):
            return None
        refs = tuple(sorted(keys))
    return len(questions), refs


class _Review(Data):
    def project(self, view):
        # A shape can be cached, a vote cannot. Never infer a citation,
        # question answer or speaker from the draft to fill a missing key.
        data = self.model_dump()
        layout = _layout(view)
        if layout is None:
            raise ValueError("invalid_review_layout")
        count, refs = layout
        if (set(data.get("answer_map", {})) != {f"q{i}" for i in range(count)}
                or set(data.get("voices", {})) != (set(refs) | {"state"} if refs else set())):
            raise ValueError("review_layout_changed")
        return data


@lru_cache(maxsize=64)
def _wire(schema, count, refs):
    # Keep period first for version comparisons. History fields are mandatory
    # in a live vote although the domain type also supports historical logs.
    fields = {
        "period": (SpeechAudit.model_fields["period"].annotation, ""),
        "personal": (Literal["none", "current", "history", "invented"], ...),
        "life": (list[str | tuple[str, str, str]], Field(max_length=5)),
    }
    for key, field in schema.model_fields.items():
        if key not in fields and key not in ("answer_map", "answer_spans", "voices"):
            fields[key] = field.rebuild_annotation(), field.default
    if count:
        slots = {f"q{i}": (str | list[str], ...) for i in range(count)}
        fields["answer_map"] = create_model("Answers", __base__=Data, **slots), ...
    if refs:
        roles = {ref: (str, ...) for ref in refs}
        fields["voices"] = create_model("Speakers", __base__=Data, state=(str, ...), **roles), ...
    return create_model(schema.__name__ + "Wire", __base__=_Review, **fields)


def contract(schema, view, message):
    """Unsupported protocols retain the existing unconstrained decoder."""
    if schema not in (SpeechAudit, Audit, PassiveCheck):
        return None, message
    layout = _layout(view)
    if layout is None:
        return None, message
    return _wire(schema, *layout), message + FORMAT
