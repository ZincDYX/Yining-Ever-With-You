"""Bind the independent reading of a multi-part question to the final spoken words."""
from typing import Annotated, Literal

from pydantic import Field

from .contracts import Data
from .memory.anchors import folded, locate
from .memory.proofs import source_units
from .review_contracts import QUESTION_PAIRS


Part = tuple[Literal["memory", "feeling", "setting", "other"], Annotated[str, Field(max_length=600)]]

QUESTION_SEMANTICS = """
先辨認本輪玩家要聽到哪些答案。questions 每個獨立答案列一項，單問也要列，依原話順序，最多六項。只有完全不需要口頭回答時才留空。
按回答需要的資料逐項分類，不猜答案，也不看資料是否齊全。問玩家或他人的資料、物品、喜好、新舊版本、共同經歷用 memory，含省略問句或假設情境中仍需要這些資料的問題。
問以寧當下的想法與情緒用 feeling，問以寧本人的身分、經歷或房間物品設定用 setting。只有其餘口頭問題才用 other。
分別詢問多人、不同時段、回憶和當下感受都要分開。選擇問句只需一個答案，保留完整選項。重複問法、前提、條件和從句不單列。
只陳述或要求操作不列入，但伴隨的口頭問題仍要列。每項使用 source_units 中對應的 u 編號，範圍不合時逐字摘出不同的連續原文。多人共用一個問題時分別摘取各人原稱。
"""

# The compact speech reviewer reads the original array form. The separate
# source reader selects its own encoding for the same question semantics.
EXTRACT = QUESTION_SEMANTICS + QUESTION_PAIRS

REVIEW = """
依 question_ids 逐項審查。額外輸出 answer_map 物件，鍵用原本的 q 編號，值填 answer_units 中最直接回答該題的一個 a 編號。
例如格式 {"q0":"a2","q1":"a0"}。多句共同作答只標最關鍵的一句，也可以給連續編號陣列。不能使用同一段兩次。
一句答多問時改填各自最短的連續答案原文。要有具體答案；只有無直接證據的一項允許摘出明確的不確定表達。
問現在的感受需要符合 state 的當下自我表達，單純回憶、反問對方或說沒忘記不能代替感受。
逐項核實人物、屬性、時段與內容。缺答填空字串，speech=missing。摘錄外的說法若和答案矛盾、轉換人物或新增無據來源，整句不能判 ok。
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
    if len(spans) != len(parts) or len(parts) > 6:
        return False
    words = folded(speech)
    quotes = [folded(span.strip()) for span in spans]
    if any(not any(c.isalnum() for c in q) for q in quotes):
        return False
    # The first occurrence of a repeated value may belong to another
    # answer. For each subset retain the earliest possible non-overlapping
    # end. Earlier ends always permit at least as many suffixes (<=64 sets).
    ends = [len(words) + 1] * (1 << len(quotes))
    ends[0] = 0
    for mask, end in enumerate(ends):
        if end > len(words):
            continue
        for i, quote in enumerate(quotes):
            bit = 1 << i
            if mask & bit:
                continue
            start = words.find(quote, end)
            if start >= 0:
                ends[mask | bit] = min(ends[mask | bit], start + len(quote))
    return ends[-1] <= len(words)


def _separate_sources(questions, evidence, target):
    """State is never testimony. Apply the same boundary to both independent
    views without passing one model's proposed answers to the other.
    """
    if not evidence or not {"memory", "feeling"} <= {kind for kind, _ in questions}:
        return
    target["answer_sources"] = {"memory": "evidence", "feeling": "state"}
    unquoted = [key for key, row in evidence.items()
                if row.get("event") and not (row.get("玩家原話", row.get("source")) or "").strip()]
    if unquoted:
        # Legacy events can lack testimony. The event tag is never enough
        # to reconstruct what the player actually said.
        target["無原話，不能還原所說內容"] = unquoted


def coordinates(speech):
    """Keep punctuation in compound quotations and preserve repeated phrases."""
    start = 0
    for i, part in enumerate(source_units(speech).values()):
        start = speech.index(part, start)
        end = start + len(part)
        yield f"a{i}", (start, end)
        start = end


def indexed_answers(speech):
    return {key: speech[left:right] for key, (left, right) in coordinates(speech)}


class Coverage(Data):
    answer_map: dict[str, str | list[str]] = Field(max_length=6)

    def resolve(self, questions, speech):
        keys = [f"q{i}" for i in range(len(questions))]
        if set(keys) != self.answer_map.keys():
            return []
        positions = dict(coordinates(speech))
        result, used = [], set()
        for key in keys:
            value = self.answer_map[key]
            if isinstance(value, str) and value not in positions:
                result.append(locate(value, speech))
                continue
            units = [value] if isinstance(value, str) else value
            if not units or used.intersection(units) or any(u not in positions for u in units):
                return []
            first = list(positions).index(units[0])
            if list(positions)[first:first + len(units)] != units:
                return []
            used.update(units)
            result.append(speech[positions[units[0]][0]:positions[units[-1]][1]])
        return result if complete(questions, result, speech) else []


REBIND = """
只檢查這份固定台詞能否完整回答各題。不得改寫台詞。只回 {"answer_map":{}}。
依 question_ids 的 q 編號逐項填一個最直接回答該題的 answer_units 編號，或各自最短且不重疊的原文答案。
核實人稱、時間、歸屬與提問的實際內容。陳述問題不算回答。漏答或答錯就填空字串。
"""


def review_view(questions, view):
    if not questions:
        return view
    result = dict(view, questions=questions)
    result["question_ids"] = {f"q{i}": part for i, part in enumerate(questions)}
    speech = view.get("以寧草稿", {}).get("speech")
    if speech:
        result["answer_units"] = indexed_answers(speech)
    _separate_sources(questions, view.get("evidence"), result)
    if result.get("answer_sources") and view.get("以寧草稿", {}).get("refs"):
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
        _separate_sources(questions, packet.get("evidence"), objective)
        packet["revision"] += REPAIR
