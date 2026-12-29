"""Fixed output coordinates for a batch of independent spoken obligations."""
from functools import lru_cache
from typing import Literal

from pydantic import Field, StrictBool, create_model

from .contracts import Data


class Answer(Data):
    text: str = Field(max_length=135)
    refs: list[str] = Field(max_length=6)


class Mark(Answer):
    subject: Literal["你（玩家）", "我（以寧）", "第三人", "不明"]
    status: Literal["memory", "feeling", "unknown", "reject"]
    standalone: StrictBool


ROLES = {"你（玩家）": "player", "我（以寧）": "yining", "第三人": "other", "不明": "unknown"}


class WithAlternative(Mark):
    alternative: Answer


class Assessment(Data):
    intent: Literal["只問舊事或感受", "需另審"]
    whole: StrictBool


@lru_cache(maxsize=18)
def shape(size, *, check, alternatives=False):
    if not 1 <= size <= 6:
        raise ValueError("question_count")
    field = WithAlternative if alternatives else Mark if check else Answer
    name = "AnswerReview" if alternatives else "AnswerCheck" if check else "AnswerSet"
    return create_model(f"{name}{size}", __base__=Assessment if check else Data,
                        **{f"q{i}": (field, ...) for i in range(size)})


def project(result, size):
    items = []
    for i in range(size):
        q = f"q{i}"
        row = getattr(result, q).model_dump()
        if isinstance(result, Assessment):
            row["role"] = ROLES[row.pop("subject")]
        items.append({"q": q, **row})
    if isinstance(result, Assessment):
        return dict(items=items, readonly=result.intent == "只問舊事或感受", whole=result.whole)
    return dict(items=items)
