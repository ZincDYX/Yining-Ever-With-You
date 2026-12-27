"""An independent, bounded reading of the player's words before the actor proposes an answer."""
from typing import Literal

from pydantic import Field

from .contracts import Data
from .memory.anchors import locate
from .memory.proofs import source_units


PROMPT = """
只閱讀這一次玩家原話，不猜房間、答案或人物設定。只輸出下列 JSON。
{"owner":"unclear","owner_words":"","presentation":"unspecified","disclosures":[],"question":"other","premise":""}
question 與 owner 分開。若問以寧自己的過去、個人習慣或人物經歷（含問題中預設的經歷）填 biography；問眼前物件的來歷或準備經過填 prop。玩家自身、兩人互動、現在感受、想像及其他都填 other。
premise 僅用於 biography。若問法預先假設了以寧的某件往事，填這段前提的連續原文，否則留空。
owner 只判斷玩家查問或請挑選的個人資料屬於誰。第一人稱單人 player，他人 other，多個主人 mixed，省略、不涉及或不明 unclear。
owner_words 必須是這次明確指定主人的最短原文，不能憑「我」出現在動詞前就認為是在問自己的資料。
presentation 只有玩家此刻明確要操作或展示實物才為 show。明說不動手、不展示、撤回、否定或只要口頭回答，用 voice，優先於前文。
沒有表態一律 unspecified。偏好選擇和是否授權操作是不同問題。
disclosures 列出直接陳述可持續保存的具體資料的分句編號，包括多人各自的事情、作品、習慣、物品或屬性與更正。
只用 source_units 中的 u 編號。假設、提問、命令、感受或戀愛事件不算資料。沒有就填 []。
"""


class SourceScope(Data):
    owner: Literal["player", "other", "mixed", "unclear"]
    question: Literal["other", "biography", "prop"] = "other"
    premise: str = Field(default="", max_length=600)
    owner_words: str = Field(default="", max_length=64)
    presentation: Literal["show", "voice", "unspecified"]
    disclosures: list[str] = Field(default_factory=list, max_length=8)

    def grounded(self, text):
        units = source_units(text)
        owner = self.owner if locate(self.owner_words, text) else "unclear"
        premise = locate(self.premise, text) if self.question == "biography" else ""
        return self.model_copy(update=dict(owner=owner, premise=premise, disclosures=[
            units[k] for k in dict.fromkeys(self.disclosures) if k in units
        ]))

    def missing(self, facts):
        # Raw observations can only request an independent fact-only read.
        # They have no authority to create a fact or grant a gesture.
        return any(not any(locate(f.value, part) for f in facts) for part in self.disclosures)

    def excludes(self, row):
        if not row.binding or not row.binding.subject or self.owner not in ("player", "other"):
            return False
        return (self.owner == "player") != (row.binding.subject == "我")
