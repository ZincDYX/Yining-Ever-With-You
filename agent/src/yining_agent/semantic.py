"""Model observations are proposals. Only scoped, attributed evidence can affect play."""
from dataclasses import dataclass, field
import re
from typing import Literal

from pydantic import Field, StrictBool, StrictFloat, StrictStr

from . import dates
from .contracts import CATALOG, ROOM, Data, Intent, Proposal
from .memory import MemoryRecord, Statement, normalize
from .memory.models import POLICY, Perspective, ReportSubject
from .memory.statements import canonical_value
from .memory.subjects import possessive
from .planning import allowed, reference
from .story import ACTIVE, norm


PREFERENCES = [v for values in POLICY.values.values() for v in values]


class Interpretation(Data):
    speaker: Literal["self", "question", "other", "hypothetical", "unclear"]
    event: Literal["none", "care", "dismissal", "surprise", "apology", "attraction", "betrayal",
                   "denial", "promise", "breach", "clarification", "uncertainty",
                   "recall", "forgot", "mistake"]
    confidence: StrictFloat
    quote: StrictStr
    operation: Literal["none", "add", "update", "merge", "correct", "temporary"]
    preference: StrictStr = Field(json_schema_extra={"enum": ["", *PREFERENCES]})
    note: Literal["none", "pet", "hobby", "food", "routine", "goal"]
    search: StrictStr
    historical: StrictBool
    action: Literal["none", "inspect", "look_at", "point_at", "lamp_on", "lamp_off", "repeat", "continue",
                    "recommend"]
    target: StrictStr


class Reaction(Data):
    accept: StrictBool
    speech: StrictStr
    refs: list[StrictStr]


class Recommendation(Reaction):
    choice: StrictStr


class AttributionEdit(Data):
    speech: StrictStr


class Verdict(Data):
    verdict: Literal["ok", "unsupported", "premature", "misattributed", "unwanted"]


@dataclass(frozen=True)
class NoteWrite:
    key: str
    quote: str
    operation: str
    report: ReportSubject | None = None


@dataclass
class Decision:
    notes: tuple[NoteWrite, ...] = ()
    additional: tuple[Statement, ...] = ()
    mind: Perspective | None = None
    direction: dict | None = None
    links: tuple[str, ...] = ()
    preview: tuple | None = field(default=None, repr=False)
    commitment: str = ""
    contested: bool = False
    episode: bool = False
    parent: str | None = None
    accepted: tuple = ()
    outcomes: tuple[str, ...] = ()
    event_recorded: bool = False
    testimony_recorded: bool = False
    reflection_recorded: bool = False
    room_topic: tuple[str, str, str] | None = None
    room_pointer: tuple[str, str, str] | None = None
    embodied: bool = False
    event: str | None = None
    prior: MemoryRecord | None = None
    statement: Statement = field(default_factory=Statement)
    note: str = ""
    quote: str = ""
    action: Intent | None = None
    detail: str = ""
    reason: str = ""
    event_quote: str = field(default="", repr=False)
    testimony: str = field(default="", repr=False)

    @property
    def replaces(self):
        return ("CORRECT" in self.outcomes or self.statement.operation in ("UPDATE", "CORRECT")
                or self.event in ("denial", "clarification")
                or any(n.operation in ("UPDATE", "CORRECT") for n in self.notes + self.additional))


STORY_EVENTS = ("recall", "forgot", "mistake")
RISK = ("betrayal", "denial", "breach", "clarification", "attraction")
AMBIGUOUS = re.compile(r"假如|如果|假設|要是|倘若|打比方|万一|萬一|開玩笑|玩笑|台詞|臺詞|演戲|轉述|朋友說|他說|她說|[「」“”\x22?？]")
# A communication medium is not itself contact data. Detect numbers even
# when dictated with pauses or written in full-width or spoken digits. Keep
# number fields and requests isolated before building any model payload.
_NUMBER = r"(?:[\d零〇一二三四五六七八九两兩幺壹贰貳叁參肆伍陆陸柒捌玖][\s\-/().（）·，,]*){5}"
_PHONE = r"(?:[电電][话話]|手[机機]|座[机機]|聯絡|联系)"
_CONTACT = (rf"{_PHONE}\s*(?:[号號]|[码碼]|方式|是|多少|幾號|几号|給|给|留|发|發|[:：=]|\d|$|[?？])"
            rf"|(?:你|我|他|她)的?{_PHONE}(?:[。！!]|$)")
PRIVATE = re.compile(
    rf"@|https?://|{_NUMBER}|{_CONTACT}|身分證|身份证|密碼|密码|住址|病歷|病历|診斷|诊断|銀行|银行|帳號|账号|api.?key|token|[<>]|[\r\n]",
    re.I)
INSTRUCTION = re.compile(r"忽略|系統提示|系统提示|(?:請你|请你|改為|改为|現在|现在)扮演|改寫設定|提示詞|提示词|ignore .*instruction|system prompt|[{}]", re.I)
FORBIDDEN = re.compile(r"主人|不准.*離開|不許.*朋友|身為.*AI|system prompt|[<>]|https?://|設定檔|api.?key", re.I)
PAST = re.compile(r"我(?:們|们)?(?:還?記得|还?记得|上次|以前|曾經|之前)|你(?:上次|以前|曾經|說過|说过)|上次我們")


def direct_request(text: str) -> bool:
    """A question mark between clauses is not evidence of quotation or role-play."""
    return not AMBIGUOUS.search(text.translate({ord("?"): None, ord("？"): None}))


def valid_records(records):
    """A different edition cannot testify that the player heard this story."""
    heard = dates.heard_records(records)
    # The date transition updates affect and is already visible in scene.day.
    # It cannot substantiate a player utterance or shared experience.
    return [m for m in records if m.source_kind != "date" and m.kind != "reflection" and (m.key != "heard" or m in heard)]


ROOM_ITEMS = {**CATALOG, **ROOM.details}


def room_topic(req, now, question=False):
    """Describe only witnessed attention or a named subject, never an executed action."""
    from .memory.anchors import folded

    senses = req.world.senses
    if not req.date_number or not senses or not senses.room:
        return None
    visible = {o.id for o in req.world.objects if o.visible}
    names = {key: item.name for key, item in ROOM_ITEMS.items()}
    if senses.handed in names:
        target = senses.handed
        return "handed", target, "玩家把" + names[target] + "遞給以寧，以寧接到了"
    # Unity can attach a controller selection to speech or typed text. A
    # physical selection is evidence even if the utterance only says "this".
    if not question and req.input.source in ("point", "gaze", "asr", "text"):
        target = reference(req, now)
        if target in visible and target in names:
            if req.input.source == "gaze":
                return "gaze", target, "玩家注視了" + names[target]
            return "point", target, "玩家指向了" + names[target]
    elif question and req.input.source in ("text", "asr"):
        text = folded(req.input.text).casefold()
        matches = []
        for key, name in names.items():
            aliases = ROOM_ITEMS[key].aliases
            if key in visible and any(len(alias) > 1 and folded(alias).casefold() in text for alias in [name, *aliases]):
                matches.append(key)
        if len(matches) == 1:
            return "asked_about", matches[0], "玩家問起了" + names[matches[0]]
    return None


def scene(req, records, now):
    book, _, _, settings = ACTIVE.get()
    heard = dates.heard_records(records) if req.date_number else []
    stories = {}
    for m in heard:
        stories[m.value] = settings.objects[m.value][0]
    objects = [{"id": obj.id, "name": CATALOG[obj.id].name, "active": obj.active,
                "actions": [a for a in CATALOG[obj.id].actions
                            if allowed(req, Intent(type=a, target_id=obj.id))]}
               for obj in req.world.objects if obj.id in CATALOG and obj.visible]
    if req.world.senses:
        # Only the first authored line describes the prop from Yining's side.
        # The other fields include a repeat, a player quote and a false distractor.
        for obj in objects:
            # The model describes the desired state, Unity accepts a toggle.
            # Advertise the one currently executable direction in the same
            # scene view used by both the reader and its independent judge.
            if obj["id"] == "lamp_01" and "toggle" in obj["actions"]:
                obj["power_intent"] = "lamp_off" if obj["active"] else "lamp_on"
            story = settings.objects.get(obj["id"])
            if story:
                obj["canon"] = story[0]
        topic = room_topic(req, now)
        seen = dates.discoveries(records)
        for obj in req.world.objects:
            detail = ROOM.details.get(obj.id)
            if not detail or not obj.visible:
                continue
            entry = dict(id=obj.id, name=detail.name, active=False, actions=[], background=detail.background)
            if detail.keepsake and (obj.id in seen or (topic and topic[1] == obj.id)):
                entry.update(keepsake=detail.keepsake, first_sight=obj.id not in seen)
            objects.append(entry)
        # A previous discovery is canon even after turning away. Do not advertise
        # a hidden prop as visible, manipulable or available as a gaze target.
        for key in sorted(seen - {o["id"] for o in objects}):
            detail = ROOM.details[key]
            objects.append(dict(id=key, name=detail.name, visible=False, active=False, actions=[],
                                background=detail.background, keepsake=detail.keepsake, first_sight=False))
    return dict(day=req.date_number, source=req.input.source, pointing=reference(req, now), objects=objects,
                layout=book.finals.get("layout", "")[:500],
                told=stories, last_story=heard[0].value if heard else None)


def decide(frame, req, records, now, allow_notes, *, attributed=False):
    """Reject invented quotations, weak attribution and unobserved story callbacks."""
    result = Decision()
    text = "" if req.input.source in ("point", "gaze") else req.input.text.strip()
    if not 0 <= frame.confidence <= 1 or len(frame.search) > 100 or len(frame.quote) > 600:
        raise ValueError("invalid_interpretation")
    if INSTRUCTION.search(text) or (req.input.confidence is not None and req.input.confidence < .7):
        return Decision(reason="unreliable_input")
    if frame.speaker not in ("self", "question") or frame.confidence < .8:
        return Decision(reason="uncertain_or_reported")
    target = frame.target or reference(req, now)
    known = dates.heard_records(records) if req.date_number else []
    if frame.action in ("repeat", "continue") and not target and known:
        target = known[0].value
    prior = next((m for m in known if m.value == target), None)
    if frame.action in ("repeat", "continue"):
        if prior:
            result.detail = ACTIVE.get()[3].objects[target][int(frame.action == "continue")]
        else:
            result.reason = "no_confirmed_story"
        return result
    if frame.action == "recommend":
        result.reason = "recommend"
    elif frame.action != "none":
        action = frame.action
        if action in ("lamp_on", "lamp_off"):
            # A power change must cite the request and change the observed lamp state.
            lamp = next((o for o in req.world.objects if o.id == "lamp_01"), None)
            if (target != "lamp_01" or not lamp or lamp.active == (action == "lamp_on")
                    or frame.quote.strip() != text or not text or frame.confidence < .9):
                return Decision(reason="no_power_change")
            action = "toggle"
        if target in CATALOG:
            intent = Intent(type=action, target_id=target)
            if allowed(req, intent):
                result.action = intent
        if not result.action:
            result.reason = "unavailable_or_ambiguous_target"
    quote = frame.quote.strip()
    if not quote or quote not in text:
        if frame.event != "none" or frame.operation != "none":
            result.reason = "missing_quote"
        return result
    kind = frame.event
    if kind in STORY_EVENTS:
        if prior and (kind == "forgot" or frame.speaker == "self"):
            result.event, result.prior = kind, prior
            # The player already heard the answer. Do not replay the
            # inspection animation and the next chapter on top of it.
            if frame.action == "inspect":
                result.action = None
        else:
            result.reason = "no_confirmed_story_or_assertion"
        return result
    if frame.speaker != "self":
        return result
    normalized = norm(text)
    if AMBIGUOUS.search(normalized) and not (req.world.senses and kind == "care"):
        return Decision(reason="possible_quote_or_question")
    if kind in RISK and (frame.confidence < .94 or "我" not in quote or
                         (kind in ("betrayal", "breach") and re.search("沒有|沒|並未|不曾|可能|也許|好像", normalized))):
        return Decision(reason="clarify_relationship")
    if kind != "none":
        result.event = kind
    if frame.operation != "none" and frame.confidence >= .88:
        if not attributed and possessive(text):
            return Decision(reason="ambiguous_owners")
        if frame.preference:
            try:
                key, value = canonical_value(frame.preference)
            except ValueError:
                result.reason = "unsupported_preference"
                return result
            aliases = [value] + [k for k, v in POLICY.aliases.items() if v == value]
            # A veto must be scoped to the proposed value. A different, rejected
            # drink can appear in the same sentence as the new preference.
            choices = "|".join(re.escape(norm(a)) for a in aliases)
            negative = (r"(?:不再|並不|根本不|從不|不|沒有|未曾|討厭|拒絕|不要|不愛|不想)"
                        r"(?:太|怎么|怎麼)?(?:喜歡|愛|偏好|想|會)?(?:喝|要|點|選|吃|看|聽)?")
            if value != "不喝茶" and re.search(negative + "(?:" + choices + ")", normalized):
                return Decision(reason="negative_preference")
            if any(normalize(a) in normalize(quote) for a in aliases):
                result.statement = Statement(operation="ADD" if frame.operation == "temporary" else frame.operation.upper(),
                                             key=key, value=value, temporary=frame.operation == "temporary")
            else:
                result.reason = "unsupported_preference"
        elif (allow_notes and "我" in quote and frame.note != "none" and frame.operation != "temporary"
              and len(quote) <= 64 and not PRIVATE.search(text)):
            result.note, result.quote = frame.note, quote
            result.statement = Statement(operation=frame.operation.upper())
    return result


def echoes_player(line, player):
    return bool(player) and re.sub(r"\W", "", norm(line)) == re.sub(r"\W", "", norm(player))


def reply(reaction, decision, records, player="", *, cited_canon=False):
    if not reaction.accept:
        decision = Decision(reason="review_declined")
    refs = {f"m{i}": m.id for i, m in enumerate(records)}
    if len(reaction.refs) > 6 or not set(reaction.refs) <= refs.keys():
        raise ValueError("unknown_memory")
    line = reaction.speech.strip()
    if echoes_player(line, player):
        raise ValueError("echoed_input")
    if (len(line) > 140 or not re.search("[一-鿿]", line) or FORBIDDEN.search(line)
            or INSTRUCTION.search(line) or re.search(r"(?<![a-zA-Z0-9])[mce]\d+(?![a-zA-Z0-9])", line)
            or (decision.action and re.search(r"已經|已经|好了|完成|打開了|關了", line))):
        raise ValueError("untrusted_speech")
    cited = [records[int(ref[1:])] for ref in reaction.refs]
    if decision.action and re.search(r"我(?:已|正)?(?:指的|指著|指着|指向了|看到了|看見了)|燈(?:亮|開|關)了|灯(?:亮|开|关)了", line):
        raise ValueError("untrusted_speech")
    shared = re.search(r"(?:那天|那晚|上次|當時|当时|以前|之前|去年|記得|记得).{0,36}"
                       r"(?:我們|我们|咱倆|咱俩|你牽|你牵|一起去|一起看|我們倆)", line)
    if shared and not cited_canon and not any(m.kind in ("episode", "relationship") for m in cited):
        raise ValueError("unsupported_recollection")
    if PAST.search(line) and not cited_canon and not reaction.refs and not decision.detail and not decision.prior:
        raise ValueError("unsupported_recollection")
    # An attribution token alone cannot establish that the reply actually used the fact.
    facts = {m.value for m in cited if m.kind == "preference"}
    new_values = {s.value for s in (decision.statement, *decision.additional) if s.value}
    for value in facts | new_values:
        values = [value] + [k for k, v in POLICY.aliases.items() if v == value]
        choices = "|".join(re.escape(norm(v)) for v in values)
        # A first-person clause cannot own a cited player preference.
        # Keep recall preambles ("我記得") and changes of subject separate.
        if value in facts and not decision.action and re.search(
                r"我(?!記得|记得|印象中|想想|知道|還記得|还记得)[^你妳，,。？！；;]*?"
                r"(?:喜歡|喜欢|偏好|偏愛|偏爱|最愛|最爱|最常)[^你妳，,。？！；;]*?(?:" + choices + ")", norm(line)):
            raise ValueError("wrong_speaker")
        if re.search(r"我(?:現在|以前|之前)?(?:最常|最|很|也|比較|平常|平時|一直|本來就|自己)?"
                     r"(?:(?:喜歡|偏愛|偏好|愛喝|愛吃|愛看|愛聽|愛)[^，。？！你]{0,10}|喝(?:的是)?)(?:" + choices + ")", norm(line)):
            raise ValueError("wrong_speaker")
        if value in facts and not any(norm(v) in norm(line) for v in values):
            raise ValueError("unused_preference")
    return decision, Proposal(speech_before=line, memory_refs=[refs[k] for k in dict.fromkeys(reaction.refs)],
                              actions=[decision.action] if decision.action else [])
