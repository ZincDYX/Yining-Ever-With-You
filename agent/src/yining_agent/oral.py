"""Commit a complete, independently verified oral answer before the state transaction.

Only the closed oral projection can authorize speech. It cannot authorize an
action, a write or a psychological event. The input lane remains authoritative
for those, even after a connection has received an opening.
"""
from dataclasses import dataclass
from time import perf_counter
from typing import Literal

from pydantic import Field, StrictBool, StrictInt, TypeAdapter, ValidationError

from . import acting, adjudication, answer_parts, episodes, perspective, planning, reactions, resolution, semantic, timing, working
from . import event_scope
from .contracts import Data, Proposal
from .dialogue import check_pending
from .memory.facts import Claim
from .story import norm
from .turn_proposal import Delivery


SYSTEM = episodes._JOINT_POLICY + """
這次先輸出完整口頭回應，再輸出背景更新。兩部分共享同一組證據，依以下次序，只輸出一次各欄，不能在後段改動前段。
who 必填 self/other/question/hypothetical/unclear。先判斷人物、事件、時間、操作與此刻語氣，先答完整，再填精細評估。不要用語助詞拖時間。
只談眼前感受、直接回應剛聽到的新消息、或單純引用已有記錄，且不依賴這次寫入和任何動作，才可填 independent=true。
新消息只接住對方說的內容，不聲稱已記住，不補寫共同經歷、時長和次數。提問逐項答完，明確區分人物和舊值。不要在答案前後另加猜測。
需要處理關係事件、許諾、行動、要求更正、角色往事、情緒反轉或其他不確定時填 false，正常擬好整句。預先判斷的掩飾程度 hide 與後段 reserve 同為 0..9。
delivery.move=speak，選填的 movement、task 放 delivery 內；其餘選填欄位放外層末尾。new_facts 即使為空也要填。
appraisal、feeling 和 reliability 一律輸出整數，尤其 certainty 是 0 到 9 的整數。只有 confidence、strength 和 listen 強度用 0 到 1 的小數。
輸出順序以這裡為準。listen 後先寫 route，再寫 delivery 的 speech、refs、move，之後才填表演和狀態。台詞一次把問題答全就停，別反問已知道的資料。
舊記憶裡的相對日期屬於當時，不能挪到現在。回答只引用實際說出的部分。純告知或改變偏好就自然接住新資訊，不用回顧舊值。
history_index 限定發言位置和事件種類。previous_last 是上次約會最後一次發言，last_turn 是上一句。選取同一時段和同類事件的證據，不能用別的話題代替。pending 或缺證據時坦白記不清，不推論事情沒發生。
route 是審查路線，僅當下反應或接住新消息且不需舊資料填 present；查詢記憶或有提問用 evidence；需操作、更正、承諾、關係事件、身世、拒絕或不確定用 full。
route=full 時 independent 必為 false。route 不授權動作或寫入。先寫自然簡短的完整回應，表情與語調僅在下方對應欄位填寫。
單純查問既有記憶用 who=question、event=none、recall=true。event=room_recall/room_forgot/room_mistake 需要已介紹的房間物件目標。即使情緒變化很小也填寫後段。
複合問題先分清所問的各個人、時段和屬性，每項用獨立短語直接回答，短語之間斷句。沒有依據的項目單獨表達不確定。感受和記憶不能互相替代。
台詞用以寧的視角。玩家原話與長期記錄中的「我」在你口中是「你」，親屬、朋友與所有格跟著原主人轉換。保留對方明說的具體細節，不照搬人稱。
{"route":"present","delivery":{"speech":"直接口語回應","refs":[],"move":"speak","tone":"gentle","strength":0.6,"face":"neutral","gesture":"none","gaze":"player"},"hide":0,
"who":"self","event":"none","select":[],
"recall":false,"period":"current","action":"none","target":"",
"independent":true,"confidence":0.97,"new_facts":[],
"appraisal":{"relevance":0,"valence":0,"certainty":0,"agency":0,"coping":0,"intensity":0,"threat":0,"reserve":0},
"feeling":{"joy":0,"anger":0,"sadness":0,"anxiety":0,"calmness":0,"persistence":0,"closeness":0,"relief":0},"reliability":0}
"""

REVIEW = """
額外必填 independent 布林值。全句包括開頭結尾都核對。只有直接、完整、與現有狀態相容且不用等待新狀態的回答可填 true。
必須只談當下反應或逐項有證據的舊記憶。新消息只能當玩家剛說的話，不能補成曾經見過的事或推算日期、次數、時長。
有關係事件、承諾、更正、動作要求、記住的保證、角色個人往事或需要等待新情緒的回答，一律 false，仍按正常標準審查。
independent=false 本身不是拒絕。台詞自相矛盾、張冠李戴或加了無據的細節才判對應錯誤。
answers 僅列台詞實際引用的記憶，不能把相關的背景或未曾說出的內容算成台詞引用。當下感受和對剛聽到的話的追問本身不構成回憶。
"""

def compatible(view, scope, vote):
    """Only reuse a concurrent vote when the question obligations still hold."""
    if (not scope or scope.question != "other" or scope.premise or scope.presentation == "show"
            or vote.life or vote.personal in ("history", "invented") or vote.scene_id):
        return False
    line = view["以寧草稿"]
    if scope.questions and not answer_parts.complete(scope.questions, vote.answer_spans, line["speech"]):
        return False
    specific = answer_parts.review_view(scope.questions, view)
    if specific.get("check_voices") and not vote.matches_speakers(specific):
        return False
    # An ungrounded event label is not a quote. Use the restricted review
    # whenever it would have removed a source the critic might have used.
    return not specific.get("無原話，不能還原所說內容")


class Audit(adjudication.SpeechAudit):
    # Old models can still submit an ordinary review. Omission never
    # grants an irreversible early presentation.
    independent: StrictBool = False

    def records(self, line, book):
        """Only a specialized audit may bind separate owners and periods."""
        return NotImplemented


_FACTS = TypeAdapter(list[Claim])


def requires_state(facts):
    return any(f.operation != "add" or f.previous or f.domain == "proposal" for f in facts)


class Header(Data):
    who: Literal["self", "other", "question"]
    event: Literal["none"]
    recall: StrictBool
    period: Literal["current", "usual", "former", "first", "history"]
    select: list[str] = Field(max_length=6)
    action: Literal["none"]
    target: Literal[""]
    hide: StrictInt = Field(ge=0, le=9)
    delivery: Delivery
    independent: StrictBool
    day: Literal[0] = 0

    @classmethod
    def read(cls, row):
        if (row.get("independent") is not True or "delivery" not in row
                or row.get("route", "present") not in ("present", "evidence")
                or list(row).index("delivery") > list(row).index("independent")
                or row.get("link") or row.get("plan_execution")
                or row.get("page", "none") != "none"
                or row.get("plan", ["none", "", "", "", 0]) != ["none", "", "", "", 0]):
            return None
        try:
            # A provider may return all fields at once, or send facts
            # ahead of the speech flag. Never overtake a known revision.
            for key in ("facts", "new_facts"):
                if key in row and requires_state(_FACTS.validate_python(row[key])):
                    return None
            value = cls.model_validate({k: row[k] for k in cls.model_fields if k in row})
        except ValidationError:
            return None
        line = value.delivery
        if row.get("route") == "present" and (value.who == "question" or value.recall or value.select):
            return None
        if (line.task or line.history or line.movement != "stay" or line.move != "speak"
                or line.gaze not in ("player", "away") or not line.speech.strip()
                or len(line.speech) > 135 or not acting.safe_text(line.speech)
                or set(value.select) != set(line.refs) or bool(line.refs) != value.recall):
            return None
        return value

    def approve(self, vote, source, book, text, previous):
        line = self.delivery
        if (not isinstance(vote, Audit) or not vote.independent or vote.speech != "ok"
                or vote.life or vote._life_error or vote.personal not in ("none", "current")
                or vote.request != "none" or vote.execution or vote.roles != "aligned"
                or vote.scene_id or not source or source.question != "other" or source.premise
                or source.presentation == "show" or norm(line.speech) == norm(text)
                or working.repeated(line.speech, previous)
                or not answer_parts.complete(source.questions, vote.answer_spans, line.speech)):
            return None
        kinds = {kind for kind, _ in source.questions}
        if not source.disclosures and (records := vote.records(line, book)) is not NotImplemented:
            return records
        if not self.recall:
            if kinds - {"feeling"} or not adjudication.present_candidate(line, vote, text, previous):
                return None
            return []
        if (kinds != {"memory"} or source.disclosures or vote.grounded != "memory"
                or set(vote.answers) != set(line.refs) or vote.period not in ("", self.period)
                or self.period != "current" and not vote.period):
            return None
        binding = event_scope.bind(book, source)
        if binding and (binding.missing or not binding.accepts(line.refs)):
            return None
        scope = resolution.EvidenceScope.resolve(book, text, self, vote, source)
        if (scope.clarify or scope.required != set(line.refs)
                or adjudication.speech_issue(vote, line, self, scope.allowed)):
            return None
        records = [book.handles[h] for h in dict.fromkeys(line.refs)]
        if any(m.expires_at or m.kind not in ("note", "preference") for m in records):
            return None
        return records


def factual_projection(read, decision, source, line, trace):
    """A room label without a target need not invalidate a pure lookup.

    Only after input authorization, compare the remaining dependency surface
    with that of an ordinary oral query. This never publishes a preview. The
    original independent speech vote and normal delivery checks still apply.
    """
    if (not source or not source.questions or source.disclosures or source.premise
            or source.presentation == "show" or any(kind != "memory" for kind, _ in source.questions)
            or trace.get("assessment") or trace.get("source_unavailable") or trace.get("coverage_unverified")
            or trace.get("revision_context") or trace.get("preference_request") == "choose"
            or read.who != "question" or not read.recall or not read.select or read.facts
            or read.event not in ("none", *semantic.STORY_EVENTS) or read.target or read.link
            or read.action != "none" or read.plan[0] != "none" or read.plan_execution or read.page != "none"
            or decision.event or decision.action or decision.accepted or decision.replaces
            or decision.commitment or not decision.mind or not line.refs or line.task or line.history
            or line.move != "speak" or line.movement != "stay" or set(read.select) != set(line.refs)):
        return None
    try:
        return Header(who=read.who, event="none", recall=True, period=read.period, select=read.select,
                      action=read.action, target=read.target, hide=read.appraisal.reserve,
                      delivery=line, independent=False, day=read.day) if read.appraisal else None
    except ValidationError:
        return None


@dataclass
class Opening:
    core: object
    req: object
    book: object
    previous: list
    trace: dict
    started: float
    confirmed: object
    header: Header | None = None
    ticket: tuple | None = None
    closed: bool = False
    pending_vote: tuple | None = None

    def prepare(self, row):
        """Private synthesis may overlap the rest of the header, never playback."""
        hide = row.get("hide")
        if (self.closed or self.ticket or self.header or reactions.published()
                or row.get("route") not in ("present", "evidence", "full")
                or type(hide) is not int or not 0 <= hide <= 9):
            return
        try:
            line = Delivery.model_validate(row.get("delivery"))
        except ValidationError:
            return
        if (line.move != "speak" or not line.speech.strip() or len(line.speech) > 135
                or not acting.safe_text(line.speech) or not set(line.refs) <= self.book.handles.keys()):
            return
        from .live import prefix
        text = prefix(line.speech) if row["route"] == "full" else line.speech
        self.ticket = self.core.preview.start(text, acting.direction_for_reserve(line, hide / 9))
        if self.ticket:
            self.trace["preview_start_ms"] = self.elapsed()

    def offer(self, row):
        if self.closed or reactions.published():
            return None
        self.header = Header.read(row)
        if self.header:
            line = self.header.delivery
            self.ticket = self.core.preview.start(line.speech, self.direction(), reuse=self.ticket)
            self.trace["oral_draft_ms"] = self.elapsed()
            if self.pending_vote:
                self.reviewed(*self.pending_vote)
        return self.header

    def reviewed(self, projection, vote, source):
        """Either the performance or the independent verdict can arrive first."""
        if self.closed or reactions.published():
            return
        self.pending_vote = (projection, vote, source)
        self.trace.setdefault("oral_review_ms", self.elapsed())
        if self.header and projection == self.header.delivery.model_dump(include=perspective.SPEECH_FIELDS):
            self.release(vote, source, self.header)

    def verify_tail(self, row):
        if self.header and Header.read(row) != self.header:
            self.closed = True
            self.trace["oral_conflict"] = True
            # Do not throw away a valid state proposal because an optional
            # plan or a later field withdrew permission for early speech.
            # Anything not already published goes through full adjudication.
            if not reactions.published():
                self.header = None

    def check_authority(self, decision):
        # If the input review finished first, never race an amended decision
        # with the original performance. A spoken line is irreversible.
        if decision and (decision.event or decision.action or decision.replaces
                         or decision.commitment or self.trace.get("assessment")
                         or self.trace.get("revision_context")):
            self.closed = True
            if reactions.published():
                self.trace["oral_late_revision"] = True

    def elapsed(self):
        return round((perf_counter() - self.started) * 1000, 2)

    def direction(self):
        return acting.direction_for_reserve(self.header.delivery, self.header.hide / 9)

    def result(self, decision):
        """The state lane can never append a gesture, substitute text or make another preview."""
        plan = reactions.published()
        decision.embodied = True
        decision.links = tuple(plan.memory_refs)
        records = [r for r in self.book.handles.values() if r.id in decision.links]
        return Proposal(speech_before=plan.speech_before, actions=[], memory_refs=plan.memory_refs), decision, records

    def release(self, vote, source, header):
        self.check_authority(self.confirmed.decision)
        if (self.closed or self.header is not header or self.trace.get("source_unavailable")
                or self.trace.get("coverage_unverified") or reactions.published() is not None):
            return
        records = header.approve(vote, source, self.book, self.req.input.text, self.previous)
        if records is None:
            return
        proposal = Proposal(speech_before=header.delivery.speech, actions=[], memory_refs=[r.id for r in records])
        try:
            planning.validate(self.req, proposal, records, generated=True)
        except ValueError:
            return
        with self.core.store.transaction() as db:
            check_pending(db, self.req)
            live = self.core.store.by_id(db, self.req.profile_id, (r.id for r in records))
            if {r.id: r for r in live} != {r.id: r for r in records}:
                return
            state = self.core.psy.state(db, self.req.profile_id)
        expression = self.core.psy.express(state).model_copy(update=self.direction())
        plan = planning.present(self.req, proposal, expression, self.core.provider.name)
        if reactions.publish(plan):
            self.core.spoken_inputs[(self.req.profile_id, self.req.turn_id)] = (self.req, self.confirmed)
            self.core.preview.commit(self.ticket, plan)
            self.trace.update(oral_release_ms=self.elapsed(), calls_at_release=timing.request_count(),
                              presented="speak", movement="stay",
                              preview_ready_at_approval=bool(self.ticket and self.ticket[1].done()))
