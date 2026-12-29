"""Small wire contracts. These votes cannot grant a memory write or an action."""
from typing import Literal

from pydantic import Field, StrictBool

from .contracts import Data
from .event_scope import EventDomain, EventWindow


class ImmediateVote(Data):
    """No evidence selectors, scores, plans or permissions on this channel."""

    scope: Literal["present", "disclosure", "other"]
    roles: Literal["aligned", "swapped"]
    supported: StrictBool
    complete: StrictBool
    independent: StrictBool


class SourceQuestion(Data):
    kind: Literal["memory", "feeling", "setting", "other"]
    span: str


class SourceLink(Data):
    lead: str
    detail: str
    subject: str


class QuestionWire(Data):
    """The restricted retry cannot carry subjects, disclosures or action permission."""

    question: Literal["other", "biography", "prop"]
    questions: list[SourceQuestion] = Field(max_length=6)
    event_domain: EventDomain = "any"
    event_window: EventWindow = "any"

    def project(self):
        data = self.model_dump()
        data["questions"] = [[part.kind, part.span] for part in self.questions]
        return data


class SourceWire(Data):
    """Closed form for constrained decoders that cannot express heterogeneous tuples."""

    owner: Literal["player", "character", "third_party", "mixed", "unclear"]
    owner_words: str
    subjects: list[str]
    items: list[str]
    presentation: Literal["unspecified", "request_display", "explicit_veto"]
    veto_words: str
    disclosures: list[str]
    question: Literal["other", "biography", "prop"]
    premise: str
    questions: list[SourceQuestion] = Field(max_length=6)
    continuations: list[SourceLink] = Field(max_length=1)
    event_domain: EventDomain = "any"
    event_window: EventWindow = "any"

    def project(self):
        data = self.model_dump()
        data["questions"] = [[part.kind, part.span] for part in self.questions]
        data["continuations"] = [[pair.lead, pair.detail, pair.subject] for pair in self.continuations]
        return data


QUESTION_FORMAT = """
按固定 JSON schema 填寫。每個 questions 元素使用 kind 和 span。無獨立提問時填 []。
各 span 必須是不同的分句編號或逐字原文。若多個問題共用同一分句，各用一段能辨認的不同原文。
省略的頂層類別填 other，不授權任何操作。
"""

SOURCE_FORMAT = """
本端使用固定 JSON schema，語義和證據要求不變。無內容時字串填空字串，陣列填 []。
questions 每一項改寫為 {"kind":"memory","span":"u0"}，原本的類別和分句編號或連續原文各佔一欄。
continuations 的每一項使用 {"lead":"u0","detail":"u1","subject":"我"}，沒有合法關係用 []。
event_domain 與 event_window 各只填一個分類，不填記憶編號。
"""


IMMEDIATE = """
只審當下的獨立口頭回應。玩家是聽者，女友沈以寧是說話的人。輸出完整 JSON：
{"scope":"present","roles":"aligned","supported":true,"complete":true,"independent":true}
先看玩家原話。純當下反應或閒聊 scope=present，直接告知新的日常事實或喜好用 disclosure。
提問、查詢回憶、關係事件、要求動作、改動資料、承諾、拒絕授權、私密事項或含糊時 scope=other。
檢查整段話，角色或行為人顛倒用 roles=swapped。未回應重點或重複敷衍用 complete=false。
只允許此刻的感受及對新消息的反應。夾帶生活史、來歷、過去的事、無據的猜測、記憶保證、聲稱行動或違背角色都用 supported=false。
只有當下語境、語氣、內容和人稱都正確，不用等待任何行為、情緒或事實更新，才可 independent=true。
"""
