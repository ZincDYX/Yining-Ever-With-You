"""Single-turn model proposal and its restricted verification boundary.

The performance is a draft. Only InputLane can authorize writes or actions.
An incomplete packet can still use the separate, constrained delivery path.
"""
import asyncio
import json
from time import perf_counter
from dataclasses import dataclass

from pydantic import Field, StrictBool, field_validator

from . import acting, adjudication, episodes, interpret, perspective, reactions, semantic, working
from .story import norm
from .review_stream import ReviewStream, projection
from .stream_audit import ClosedFields


class Delivery(acting.Performance):
    task: str = ""
    history: list[str] = Field(default_factory=list, max_length=5)

    @field_validator("speech")
    @classmethod
    def single_paragraph(cls, value):
        # A line break between complete sentences is layout, not content.
        # Keep any unsafe or non-sentence break for the normal rejection.
        parts = value.splitlines()
        if len(parts) < 2 or not all(not part.strip() or part.rstrip()[-1] in "。！？!?…" for part in parts[:-1]):
            return value
        joined = "".join(part.strip() for part in parts)
        return joined if acting.safe_text(joined) else value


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
                **({"frame": actor["frame"]} if "frame" in actor else {}),
                earlier_player_quotes=packet["earlier"], avoid_phrasing=packet["avoid_phrasing"],
                recent_delivery=packet.get("delivery", []),
                room={k: v for k, v in actor["scene"].items()
                      if k not in ("senses", "source", "objects", "pointing")})


def delivery(value):
    if not isinstance(value, dict):
        return None
    # A spoken proposal and a physical displacement use separate channels.
    # A stationary direction cannot grant motion, a goal, or an action.
    if (value.get("move") in ("stay", "none") and value.get("movement", "stay") == "stay"
            and isinstance(value.get("speech"), str) and value["speech"].strip()):
        value = dict(value, move="speak", movement="stay")
    try:
        return interpret.performance(Delivery, value)
    except ValueError:
        return None


def passive_read(read, packet, trace):
    """May defer input review until speech closes. This is not a grant."""
    text = packet["player"]
    return bool(text and read.who in ("self", "question") and read.confidence >= .88
                and read.event == read.action == read.page == read.plan[0] == "none"
                and not any((read.target, read.link, read.facts, read.plan_execution,
                             read.reliability, read.promise_target, read.target_span,
                             trace.get("invalid_claims"), trace.get("ignored_optional"), trace.get("reading_retry_field")))
                and read.appraisal and read.feeling and not packet.get("pointing")
                and read.affection_target == "none" and read.outcome == read.promise_window == "unknown"
                and not semantic.INSTRUCTION.search(text) and not semantic.FORBIDDEN.search(text))


def passive_candidate(read, line, packet, previous, trace):
    """Read-only turns cannot authorize a factual write, actuator, goal or event."""
    return bool(line and passive_read(read, packet, trace) and not line.task
                and line.movement == "stay" and line.gaze in ("player", "away") and line.move == "speak"
                and acting.safe_text(line.speech) and 0 < len(line.speech.strip()) <= 135
                and norm(line.speech) != norm(packet["player"]) and not working.repeated(line.speech, previous))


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
                   or any(c not in ("confirmed", "relationship") for c in trace["claims"])), mind.goal if mind else "")

    def view(self):
        return dict(event=self.event, emotion=self.feeling, requested=self.action, selected=self.selected,
                    unconfirmed=self.pending, goal=self.goal)


class JointStream(ReviewStream):
    """Start independent input review on closed fields, not a guessed completion.

    The same normalized projection is compared again by ReviewStream.resolve.
    No partial text can reach playback or mutate state.
    """

    def __init__(self, review, overlap, *, start_audit=None, reset_audit=None, trace=None, combine=None,
                 opening=None, on_header=None, on_route=None, withdraw=None):
        super().__init__(review.fields, review.check, aliases=review.aliases)
        self.overlap = overlap
        self.start_audit = start_audit
        self.reset_audit = reset_audit
        self.trace = trace if trace is not None else {}
        self.line = None
        self.standalone = False
        self.combine = combine
        self.opening = opening
        self.on_header = on_header
        self.on_route = on_route
        self.withdraw = withdraw

    def _observe(self, data):
        if self.overlap and self.overlap.observe_reading(data):
            raw = data.get("delivery")
            if isinstance(raw, dict):
                self.overlap.observe_voice(raw)

    def _prefix(self, row):
        if "listen" in row:
            reactions.offer(row["listen"], self.trace)
        self._observe(row)
        raw = row.get("delivery")
        # Only sealed speech, evidence handles and move go to the critic.
        # Voice synthesis and publication still require the full performance.
        if self.on_route and "route" in row and self.on_route(row["route"], raw):
            self.on_route = None
            self.trace["route_ms"] = round((perf_counter() - self.started) * 1000, 2)
        if self.opening and isinstance(raw, dict) and perspective.SPEECH_FIELDS <= raw.keys():
            self.trace.setdefault("lead_ms", round((perf_counter() - self.started) * 1000, 2))
            if not self.overlap or not self.overlap.ticket:
                self.opening.prepare(row)
                if self.overlap:
                    self.overlap.ticket = self.opening.ticket
        # The scalar after the delivery object seals the oral projection.
        if (self.opening and not self.opening.header and isinstance(raw, dict)
                and "independent" in row and self.opening.offer(row)):
            if not self.standalone:
                self.standalone = True
                self.start_audit(self.opening.header.delivery)
            if self.overlap:
                self.overlap.ticket = self.opening.ticket
        if self.on_header and ("independent" in row or row.get("event", "none") != "none"
                               or row.get("action", "none") != "none"):
            self.on_header(self.opening.header)
            self.on_header = None
        checked = None
        if (self.task is None and ("new_facts" in row or "facts" in row)
                # The oral projection is already under review. Starting a
                # write audit with a guessed empty plan causes two requests
                # when a nonempty plan arrives in the trailing fields.
                and (not self.opening or "plan" in row and not self.opening.header)
                and {"who", "event", "confidence", "recall", "appraisal", "feeling", "reliability"} <= row.keys()):
            try:
                checked = episodes.decode(json.dumps(row), {})
            except ValueError:
                pass
        # On streaming gateways the input normally closes before the line.
        # Reserve the joint audit only while the unaided reader and the
        # current projection both describe a turn without side effects.
        if checked and self.combine and not self.standalone and self.combine(checked, raw):
            return
        if (not self.standalone and self.start_audit and isinstance(raw, dict)
                and perspective.SPEECH_FIELDS <= raw.keys()):
            # This check receives no partial emotion or action fields. Once
            # started the independent input audit is mandatory for this turn.
            draft = delivery({"tone": "gentle", "strength": .5, "gaze": "player", **raw})
            if draft:
                self.start_audit(draft)
                self.standalone = True
        if checked is None:
            return
        # The authority projection can close before speech. Resolve compares
        # every field again, including later overrides of optional defaults.
        self.early = projection(checked.model_dump(mode="json"), self.fields)
        self.trace["input_lead_start_ms"] = round((perf_counter() - self.started) * 1000, 2)
        self.task = asyncio.create_task(self.check(self.early))

    async def consume(self, pieces):
        self.line = None
        self.started = started = perf_counter()
        fields = ClosedFields(self._prefix)
        raw = ""
        count = 0
        async for part in pieces:
            if not part:
                continue
            count += 1
            if count == 1:
                self.trace["first_content_ms"] = round((perf_counter() - started) * 1000, 2)
            start = len(raw)
            raw += part
            # A complete response in one packet has no remaining generation
            # to overlap. Keep its normal combined read-only audit available.
            if count > 1 or not raw.rstrip().endswith("}"):
                fields.feed(raw, start)
        self.trace["stream_chunks"] = count
        data = json.loads(raw)
        if isinstance(data, dict):
            if self.opening:
                self.opening.verify_tail(data)
            reactions.offer(data.get("listen"), self.trace)
            self.line = delivery(data.get("delivery"))
            if self.opening and not self.opening.header:
                self._prefix(data)
            self._observe(data)
        return raw

    async def discard_partial(self):
        if self.withdraw:
            self.withdraw()
        await super().discard_partial()
        if self.reset_audit:
            await self.reset_audit()
        self.line = None
        self.standalone = False
        if self.opening:
            self.opening.header = self.opening.ticket = None
            self.opening.pending_vote = None
        if self.overlap:
            self.overlap.reset()
