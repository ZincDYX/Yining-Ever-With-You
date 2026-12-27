"""Bind the independent reading of a multi-part question to the final spoken words."""
from typing import Annotated, Literal

from pydantic import Field

from .memory.anchors import folded, locate


Part = tuple[Literal["memory", "feeling", "setting", "other"], Annotated[str, Field(max_length=600)]]

EXTRACT = """
另做一次拆問：若 player 要求回答兩件以上的事，questions 依序逐項填 [類別,source_units中對應的u編號]，原句中同一分句有多個問題時才填各自最短且可辨認的連續提問原文，
多個人、不同時間、回憶與現在的心情都要分開。即使同一句、沒有問號也要拆，最多六項。
以要回答的問題數為準，不能把一個問題的時間、地點、關係、假設或從句另算一問。分句編號不足以表達完整問題時，抄錄含條件的整段提問原文。
先分清玩家與以寧。玩家問自己或其他人的資料、物品、喜好、兩人共同經歷用 memory；問以寧當下想法與情緒用 feeling；問以寧本人的經歷、身分或房間物品設定才用 setting；其餘 other。
只列需要口頭回答的事，不列寒暄、單純陳述、執行動作或重複問法。不要改寫原文。
若要求實際操作物品並另外口頭回答一個問題，這個問題也要列入，即使只有一項。其餘零或一項時省略 questions。
"""

REVIEW = """
這份輸入含 questions。額外輸出 answer_spans 字串陣列，長度和順序與 questions 相同。
每項必須從草稿摘出直接回答該問的最短連續原文，各項片段不重疊。只有確實不知道的項目允許摘出明確的不確定表達。
問現在的感受需要符合 state 的當下自我表達，單純回憶、反問對方或說沒忘記不能代替感受。
每項都要分別核實人物、屬性、時段與內容。缺答任一項填空字串，speech=missing。不得用同一句的無關片段湊數。
"""

REPAIR = """
玩家有口頭問題。按 objective.questions 逐項回應，合成自然短句，必要時可超過平常的字數。
記憶用可用記錄，角色經歷用直接來源，無證據的部分明說沒把握，不要否定前提或假定它發生過。
問當下感受就另說自己此刻的感覺，依 state，不替玩家猜動機。別只複述事情。保留有依據的各項，勿遺漏。
"""


def grounded(parts: list[Part], text: str) -> list[Part]:
    """The proposal can narrow the review, but cannot add a premise or a source."""
    result = []
    for kind, phrase in parts:
        literal = locate(phrase.strip(), text)
        if literal and all(quote != literal for _, quote in result):
            result.append((kind, literal))
    return result if len(result) >= 2 or len(parts) == 1 else []


def complete(parts: list[Part], spans: list[str], speech: str) -> bool:
    """Each obligation needs a distinct, verbatim answer, in any speech order."""
    if not parts:
        return True
    if len(spans) != len(parts):
        return False
    available = folded(speech)
    # Reserve longer quotes first so a short repeated value cannot consume
    # the only occurrence of a more specific answer.
    for phrase in sorted(spans, key=len, reverse=True):
        quote = folded(phrase.strip())
        if not any(c.isalnum() for c in quote) or quote not in available:
            return False
        available = available.replace(quote, "\0", 1)
    return True


def review_view(questions, view):
    if not questions:
        return view
    return dict(view, questions=questions)


def revise(questions, packet):
    if questions:
        objective = packet["objective"]
        if objective.get("answerable") is False:
            # An empty ledger cannot answer a memory question. It says
            # nothing about a second question on authored facts or feelings.
            objective.pop("hide_premise", None)
            objective.pop("answerable")
            packet["revision"] = "沒有可用的存檔記憶。別猜以前的事，refs=[]。"
        objective["questions"] = questions
        packet["revision"] += REPAIR
