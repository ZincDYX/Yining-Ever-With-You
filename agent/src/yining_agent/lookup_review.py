"""Constrained review for spoken memory questions, without write or action authority."""
from time import perf_counter
from typing import Literal

from pydantic import Field, StrictBool

from . import answer_parts, episodes, oral
from .contracts import Data
from .model_request import RequestBudget, request
from .structured_output import live_format

PROMPT = """
你只審查以寧對記憶問題的整句回答。從玩家問題和說出的文字獨立找 evidence，不猜草稿本意。
逐一核對人稱、人物、事件、屬性、限定條件、新舊版本和發言時間。不能把別人或別次事件混在一起。
questions 按順序列出各個問題。spans 每題填一段答句中的最短完整連續原文，逐字照抄，各段不可重疊，不能填編號、問題或摘要。漏答填空字串，speech=missing。
answers 只列台詞實際用到的記憶編號，無關的背景不要列。一條證據可以回答多個不同的細節。
沒有依據的補充、臆測或暗示用 unsupported，人物錯置用 owner 和 swapped，時序錯置用 time。
只有整句符合人設、直接答全、全部事實有證據、只談記憶及眼下感受、不需要任何狀態更新才可 ok 且 independent=true。
personal 說明有無以寧的私人敘述，當下感受 current，往事 history，捏造 invented，沒有 none。
有角色自身經歷、場景操作、承諾、要求修改或選擇、需要新情緒時，special=true 交完整審查。
只輸出 JSON。period 是實際引用的資料時段，同時引用新舊值用 history。"""


class LookupVote(Data):
    special: StrictBool
    personal: Literal["none", "current", "history", "invented"]
    roles: Literal["aligned", "swapped"]
    period: Literal["current", "usual", "former", "first", "history", "day"]
    answers: list[str] = Field(max_length=6)
    spans: list[str] = Field(max_length=6)
    speech: Literal["ok", "owner", "time", "unsupported", "ooc", "echo", "missing", "premature"]
    independent: StrictBool

    def project(self, view):
        if self.speech == "ok" and self.roles == "aligned" and (self.special or self.personal == "history"):
            return None
        text = view["以寧草稿"]["speech"]
        supported = bool(self.answers and set(self.answers) <= view["evidence"].keys())
        # Use literal excerpts only. No accidental decoding of a literal
        # string as a positional ID when the two happen to be identical.
        context = dict(view, answer_units={})
        vote = oral.Audit.model_validate(dict(
            speech=self.speech if supported else "unsupported", grounded="memory" if supported else "unsupported",
            answers=self.answers, period=self.period, roles=self.roles, personal=self.personal, life=[],
            independent=self.independent and supported,
            answer_spans=self.spans), context=context)
        if not answer_parts.complete(view["questions"], self.spans, text):
            vote.independent = False
        return vote


def eligible(judge, view, questions):
    line = view["以寧草稿"]
    refs = line.get("refs")
    return (questions and all(kind == "memory" for kind, _ in questions)
            and live_format(getattr(judge, "live_format", None)) == "json_schema"
            and not view.get("current_facts") and not view.get("check_voices")
            and not view.get("initiative_review") and not view.get("無原話，不能還原所說內容")
            and not view.get("scene", {}).get("pointing") and not view.get("scene", {}).get("handoff")
            and line.get("move") == "speak" and isinstance(refs, list) and bool(refs)
            and all(isinstance(ref, str) and ref in view["evidence"] for ref in refs))


async def check(judge, view, trace, standard):
    """One vote for attribution and coverage. Rejections are never retried."""
    started = perf_counter()
    data = {k: view[k] for k in ("玩家原話", "questions", "evidence", "state", "character",
                              "player_profile", "dialogue", "event_scope") if k in view}
    data["reply"] = view["以寧草稿"]["speech"]
    try:
        raw = await request(judge, episodes.BOUNDARY + PROMPT, data, 320, stage="speech_review",
                            schema=LookupVote, window=RequestBudget(judge, attempts=1))
        vote = LookupVote.model_validate_json(raw).project(view)
    except ValueError:
        trace["lookup_review"] = "invalid"
    else:
        if vote is not None:
            trace["speech_review_ms"] = round((perf_counter() - started) * 1000, 2)
            trace["lookup_review"] = "indexed"
            return vote
        trace["lookup_review"] = "special"
    return await standard()
