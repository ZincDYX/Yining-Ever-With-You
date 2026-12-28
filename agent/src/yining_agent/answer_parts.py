"""Bind the independent reading of a multi-part question to the final spoken words."""
from typing import Annotated, Literal

from pydantic import Field

from .memory.anchors import folded, locate


Part = tuple[Literal["memory", "feeling", "setting", "other"], Annotated[str, Field(max_length=600)]]

EXTRACT = """
另做一次拆問：若 player 要求回答兩件以上的事，questions 依序逐項填 [類別,source_units中對應的u編號]，原句中同一分句有多個問題時才填各自最短且可辨認的連續提問原文，
多個人、不同時間、回憶與現在的心情都要分開。即使同一句、沒有問號也要拆，最多六項。
按需要幾個獨立答案拆分。只需選一項的選擇問句只有一個答案，保留整段連續原文，不把選項逐一列為問題。若要求分別評價各項，才逐項列出。
不能把一個問題的時間、地點、關係、假設或從句另算一問。分句編號不足以表達完整問題時，抄錄含條件的整段提問原文。
先分清玩家與以寧。玩家問自己或其他人的資料、物品、喜好、兩人共同經歷用 memory；問以寧當下想法與情緒用 feeling；問以寧本人的經歷、身分或房間物品設定才用 setting；其餘 other。
只列需要口頭回答的事，不列寒暄、單純陳述、執行動作或重複問法。不要改寫原文。
若要求實際操作物品並另外口頭回答一個問題，這個問題也要列入，即使只有一項。單一回憶問題也要列一項 memory。單問此刻情緒列一項 feeling 並填 question=other，沒有其他提問用 []。
"""

REVIEW = """
這份輸入含 questions。額外輸出 answer_spans 字串陣列，長度和順序與 questions 相同。
每項必須從草稿摘出直接回答該問的最短連續原文，各項片段不重疊。只有確實不知道的項目允許摘出明確的不確定表達。
問現在的感受需要符合 state 的當下自我表達，單純回憶、反問對方或說沒忘記不能代替感受。
每項都要分別核實人物、屬性、時段與內容。缺答任一項填空字串，speech=missing。不得用同一句的無關片段湊數。
若有一部分依存檔明確回答，其他部分確實無依據且只表達不確定，整體 grounded=memory，answers 僅列有依據的記錄；整段都答不出才用 unknown。猜測仍為 unsupported。
"""

SPEAKERS = """
另填 voices 物件，所有值都是字串。按台詞實際意思逐項標註，不按正確答案推想：
鍵為草稿 refs 各編號，值為該段台詞中的事件陳述人、屬性主體或動作執行者（player/yining/other）。另加 state 鍵，值為感受者，涉及信任改填「信任者>被信任者」，兩端用同樣代號。角色不清、矛盾或新增消息來源填 unknown。
"""

CURRENT_STATE = """
只問當下感受。逐句區分主觀感受和用來解釋心情的客觀經歷。角色的興趣、習慣、計畫不能證明某次經歷真的發生。
若提及做過的具體活動、去處、見聞，必須有對應的當次記錄，否則 personal=invented 且 speech=unsupported。單純表述心情或變化用 personal=current。
"""

REPAIR = """
玩家有口頭問題。按 objective.questions 逐項回應，合成自然短句，必要時可超過平常的字數。
記憶用可用記錄，角色經歷用直接來源，無證據的部分明說沒把握，不要否定前提或假定它發生過。
問當下感受就另起一句，直接說自己此刻的感覺，依 state，不替玩家猜動機、反問或補傳聞。保留有依據的各項，勿遺漏。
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
    result = dict(view, questions=questions)
    if ({"memory", "feeling"} <= {kind for kind, _ in questions}
            and view.get("以寧草稿", {}).get("refs") and view.get("evidence")):
        # The critic extracts roles from the words without seeing the actor's
        # expected answers. A legacy request doesn't require this extra field.
        result["check_voices"] = True
    return result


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
