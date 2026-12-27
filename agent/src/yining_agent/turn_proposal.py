"""Single-turn model proposal and its restricted verification boundary.

The performance is a draft. Only InputLane can authorize writes or actions.
An incomplete packet can still use the separate, constrained delivery path.
"""
import json
from dataclasses import dataclass

from pydantic import StrictBool

from . import acting, adjudication, episodes, interpret, perspective, semantic, working
from .story import norm
from .review_stream import ReviewStream


class Delivery(acting.Performance):
    task: str = ""


class PassiveCheck(adjudication.SpeechAudit):
    passive: StrictBool
    coherent: StrictBool


PASSIVE = """
同時核對本輪輸入，額外必填兩個布林值 passive 和 coherent。
passive 表示 player 確實只閒聊、發表感想或查詢既有證據，沒有新事實、關係事件、物件介紹、承諾、行動或要求更改資料。
coherent 表示情緒變化與這次情境及說法相容。拿不準填 false。不得以通過此項代替台詞查證。"""


def joint_view(reader, packet):
    """One snapshot, one set of handles. Quotes and authored fiction stay distinct."""
    actor = perspective.actor(packet)
    evidence = {}
    for key, item in actor["evidence"].items():
        raw = reader["evidence"][key]
        entry = dict(item)
        for field in ("actor", "subject"):
            if field in raw and item.get(field) != raw[field]:
                entry[field + "_label"] = item.get(field)
                entry[field] = raw[field]
        evidence[key] = entry
    return dict(reader, evidence=evidence, character=actor["character"], recent=packet["recent"],
                earlier_player_quotes=packet["earlier"], avoid_phrasing=packet["avoid_phrasing"],
                recent_delivery=packet.get("delivery", []),
                room={k: v for k, v in actor["scene"].items()
                      if k not in ("senses", "source", "objects", "pointing")})


def delivery(value):
    if not isinstance(value, dict):
        return None
    try:
        return interpret.performance(Delivery, value)
    except ValueError:
        return None


def passive_candidate(read, line, packet, previous, trace):
    """Read-only turns need one independent check of the input and response.

    This route cannot authorize a factual write, actuator, goal or relationship event.
    Claims still go through the same speaker, reference and stance checks.
    """
    text = packet["player"]
    return bool(line and text and read.who in ("self", "question") and read.confidence >= .88
                and read.event == read.action == read.page == read.plan[0] == "none"
                and not any((read.target, read.link, read.facts, read.plan_execution,
                             read.reliability, read.promise_target, read.target_span, line.task,
                             trace.get("invalid_claims"), trace.get("ignored_optional"), trace.get("reading_retry_field")))
                and read.appraisal and read.feeling and not packet.get("pointing")
                and read.affection_target == "none" and read.outcome == read.promise_window == "unknown"
                and line.movement == "stay" and line.gaze in ("player", "away") and line.move == "speak"
                and not semantic.INSTRUCTION.search(text) and not semantic.FORBIDDEN.search(text)
                and acting.safe_text(line.speech) and 0 < len(line.speech.strip()) <= 135
                and norm(line.speech) != norm(text) and not working.repeated(line.speech, previous))


def passive_authority(check):
    if (not isinstance(check, PassiveCheck) or not check.passive or not check.coherent
            or check.execution or check.scene_id or check.request != "none" or check.roles != "aligned"):
        return None
    return adjudication.InputAudit(event="none", approved=[], coverage=True, mind=True, action=False)


@dataclass(frozen=True)
class BoundTurn:
    """Verified constraints for wording or a repair, never a second reading."""
    event: str
    feeling: dict
    action: str
    selected: tuple
    pending: bool
    goal: str

    @classmethod
    def bind(cls, read, decision, trace):
        action = decision.action
        mind = decision.mind
        return cls(decision.event or "none",
                   read.feeling._asdict() if mind and read.feeling else {},
                   f"{action.type}@{action.target_id}" if action else "",
                   tuple(read.select), bool(trace.get("incomplete_input")
                   or any(c != "confirmed" for c in trace["claims"])), mind.goal if mind else "")

    def view(self):
        return dict(event=self.event, emotion=self.feeling, requested=self.action, selected=self.selected,
                    unconfirmed=self.pending, goal=self.goal)


class JointStream(ReviewStream):
    """Start independent input review on closed fields, not a guessed completion.

    The same normalized projection is compared again by ReviewStream.resolve.
    No partial text can reach playback or mutate state.
    """

    def __init__(self, review, overlap):
        super().__init__(review.fields, review.check, aliases=review.aliases, observe=self._observe)
        self.overlap = overlap
        self.line = None

    def _observe(self, data):
        if not self.overlap:
            return True
        if not self.overlap.observe_reading(data):
            return False
        raw = data.get("delivery")
        return isinstance(raw, dict) and self.overlap.observe_voice(raw)

    def _offer(self, text):
        try:
            row = json.loads(text + "}")
            if not isinstance(row, dict):
                return
            self._observe(row)
            if (not row.get("new_facts") and not row.get("facts")
                    and row.get("event", "none") == row.get("action", "none") == "none"):
                return
            if "plan" not in row or "page" not in row or "action" not in row or "target" not in row:
                return
            # Convert compact vectors to named, bounded axes before starting
            # the independent audit. Do not speculate on optional plan fields.
            checked = episodes.decode(json.dumps(row), {})
            super()._offer(checked.model_dump_json()[:-1])
        except ValueError:
            return

    async def consume(self, pieces):
        self.line = None
        raw = await super().consume(pieces)
        data = json.loads(raw)
        if isinstance(data, dict):
            self.line = delivery(data.get("delivery"))
            self._observe(data)
        return raw

    async def discard_partial(self):
        await super().discard_partial()
        self.line = None
        self.observe = self._observe
        if self.overlap:
            self.overlap.reset()
