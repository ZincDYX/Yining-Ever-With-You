"""Bind one reading to player testimony and the existing relationship timeline."""
import re
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictFloat, StrictInt, ValidationError

from . import agenda, continuity, dates, semantic
from .acting import safe_text
from .contracts import Data, TurnRequest
from .grounded_facts import _asserted_span
from .grounded_moments import action_parts, disclosure_source, statements
from .memory.anchors import folded, locate
from .memory.models import Feeling, Perspective
from .memory.proofs import source_units
from .memory.subjects import possessive
from .psychology.evidence import HYPOTHESES
from .psychology.service import relationship_statuses


Rating = Annotated[StrictInt, Field(ge=0, le=9)]
Shift = Annotated[StrictInt, Field(ge=-9, le=9)]


class Affect(Data):
    scope: Literal["direct", "other", "reported", "question", "hypothetical", "recall", "unclear"]
    event: Literal["none", "care", "dismissal", "surprise", "promise", "fulfillment", "breach", "disclosure",
                   "apology", "betrayal", "breakup", "attraction", "uncertainty", "denial",
                   "clarification", "recall", "forgot", "mistake"]
    quote: str = Field(max_length=600)
    confidence: StrictFloat = Field(ge=0, le=1)
    link: str = Field(default="", max_length=32)
    # Disclosures carry an application-resolved input clause in memory.
    # This is not the 96-character wire target or durable excerpt.
    target: str = Field(default="", max_length=600)
    same_day: StrictBool = False
    appraisal: tuple[Rating, Shift, Rating, Rating, Rating, Rating, Rating, Rating] | None = None
    feeling: tuple[Shift, Shift, Shift, Shift, Shift, Rating | None, Shift, Shift] | None = None
    reliability: Shift | None = None


class AppraisalFields(Data):
    relevance: Rating
    valence: Shift
    certainty: Rating
    agency: Rating
    coping: Rating
    intensity: Rating
    threat: Rating
    reserve: Rating


class FeelingFields(Data):
    joy: Shift
    anger: Shift
    sadness: Shift
    anxiety: Shift
    calmness: Shift
    persistence: Rating | None
    closeness: Shift
    relief: Shift


class CitedAffect(Affect):
    target: str = Field(default="", max_length=96)
    quote: str = Field(pattern=r"^(player|u[0-9]{1,3})$")
    appraisal: AppraisalFields | None
    feeling: FeelingFields | None


def ratings(raw, model):
    """Map named wire scores by key, not by the provider's output order."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.keys() != model.model_fields.keys():
        return {}  # Fail existing score validation without fabricating a neutral vector.
    return tuple(raw[key] for key in model.model_fields)


AFFECT_GUIDE = """
無新感受或事件填 affect=null。只評玩家此刻直接對以寧說的話（scope=direct，quote 填該事件的 u 編號，涉及多個分句時填 player 表示本輪整段，confidence 0..1）。
轉述、假設、回顧、提問、歸屬不清填 null，否定不算承認。只有感受用 event=none。
同一段同時說明感受、理由和決定，event 優先記錄直接改變兩人關係的言語行為，背景感受只影響評估。伴侶本人當面提出結束關係用 breakup，引用做出決定的分句；擔心、詢問或假設都不算。
betrayal 限本人承認戀愛不忠，attraction 限對第三人心動，向伴侶示愛用 care。recall/forgot/mistake 限已聽過的物件故事。
disclosure 僅限玩家明確坦白自己已做了影響雙方、需要面對的事，且不屬於上述事件或失約。不得推定不忠、違約或第三者威脅。
須同時確認玩家本人是行為人、事情確已發生、對兩人關係有影響。普通近況、意願、承諾、計畫、假設、否認、轉述都不算。
disclosure 的 quote 必須選直接描述已經做了什麼的單個 u 編號，不能選 player。target 留空。程式會從該編號取回完整原話，包括同一句裡的主語和限定條件。
為舊事致歉用 apology，在 event 冒號後選該事 unresolved 編號。fulfillment 限已履行的外部約定，並連 open。玩家承認自己未遵守約定用 breach，有對應的 open 才附上編號，首次得知失約時不填編號。
關聯舊事時，quote 優先選直接表達歉意、履約或失約的 u 編號。依完整陳述判斷具體所指，分開判斷後續計畫或提問。承認錯誤並致歉不代表已完成補救，也不代表對方已原諒。
除 disclosure 外，target 填 attraction 的第三人原詞或故事、承諾的物件 id。其餘 target 留空。same_day 僅承諾本次內履行時為 true。
appraisal 按以寧如何理解這件事評估關係相關性、利弊、確定性、責任、應對、影響強度、新增第三者威脅、掩飾。整數 0..9，valence 利弊可負。
根據 state 和過去的關係評估這件事帶來的改變。零表示對該方面沒有影響。不能評估時填 null，勿用全零佔位。
feeling 為喜、怒、悲、焦慮、平靜、持續程度、親近、釋然。除持續程度 0..9 外填整數變化 -9..9，增強為正。
reliability 為可靠性判斷變化 -9..9，無新證據填 0。無法評估的分數組填 null。
"""


def decode_affect(raw, trace: dict) -> Affect | None:
    """Abstain from scoring only if every defect is a numeric rating outside its scale."""
    if raw is None:
        return None
    if (isinstance(raw, dict) and raw.get("event") != "disclosure"
            and isinstance(raw.get("target"), str) and len(raw["target"]) > 96):
        trace["affect_status"] = "invalid"
        return None
    try:
        return Affect.model_validate(raw)
    except ValidationError as exc:
        defects = exc.errors(include_input=False, include_context=False, include_url=False)
        if any(not error["loc"] or error["type"] not in ("greater_than_equal", "less_than_equal")
               or error["loc"][0] not in ("appraisal", "feeling", "reliability") for error in defects):
            trace["affect_status"] = "invalid"
            return None
        trace["affect_status"] = "out_of_range"
        return Affect.model_validate(dict(raw, appraisal=None, feeling=None, reliability=None))


def _quotation(text, proposed):
    """Require a complete source clause, so a substring cannot omit its own negation."""
    quote = locate(proposed.strip(), text)
    if not quote or text.count(quote) != 1 or not any(c.isalnum() for c in quote):
        return ""
    if any(c in quote for c in '？?「」『』“”"'):
        return ""
    left, _, right = text.partition(quote)
    left, right = left.rstrip(), right.lstrip()
    stops = "，,。.!！;；"
    if left and left[-1] not in stops + "？?":
        return ""
    if right and quote[-1] not in stops and right[0] not in stops:
        return ""
    return quote


def _asserted_quote(text, quote):
    """A later question cannot turn a complete earlier statement into one."""
    start = text.index(quote)
    end = start + len(quote)
    context = text[:end] if quote.endswith(("。", ".", "！", "!")) else text
    return _asserted_span(context, start, end)


# A denial must govern a predicate. Exclude lexical compounds in which the
# same character marks time, degree or manner instead of negating the verb.
_NEGATION = re.compile(r"(?:没|未(?!来(?!得及|过|到))|不(?!已|禁|由自主|知不觉))(?=\w)")
_BACKREF = (r"(?:(?:刚才|刚刚|方才)?(?:我说的)?(?:[这那上前]一?(?:句话?|段话|番话|个说法)|[这那]话?)"
            r"|(?:我)?(?:刚才|刚刚|方才)(?:我)?说的(?:话)?)")
_WITHDRAWAL = re.compile(
    rf"(?:但(?:是)?|不过|其实)?(?:"
    rf"{_BACKREF}(?:其实|完全|都)?(?:是?假的?|不是(?:真的?|事实|我说的)|是[他她]说的|"
    r"不属实|是?错的|不算数?|作废|(?:我)?(?:收回|撤回)了?)"
    rf"|(?:我)?(?:收回|撤回)(?:了)?{_BACKREF}"
    r"|(?:我)?(?:刚才|刚刚|方才)?(?:说错了|讲错了|说谎了|骗你的|开玩笑的)|当我没说)"
    r"[啦啊了]?$"
)


def _withdrawn(text, quote, target):
    """Only an adjacent correction can retract this utterance, not a later topic."""
    _, _, rest = text.partition(quote)
    clauses = list(source_units(quote).values())
    following = next(iter(source_units(rest).values()), "")
    for part in [*clauses[1:], following]:
        clause = folded(semantic.norm(part))
        if _WITHDRAWAL.fullmatch(clause):
            return True
        # A denial referring back to the same person can start a new sentence.
        if not target or not _NEGATION.search(clause):
            continue
        person = rf"(?:{re.escape(folded(target))}|他|她)"
        if re.fullmatch(r"(?:但(?:是)?|不过|其实)?我?(?:其实|并|从来)?"
                        rf"(?:(?:不|没|未)(?:有|曾|再)?(?:喜欢|爱)(?:过)?{person}了?"
                        rf"|对{person}(?:并)?(?:没|不|未)(?:有|曾|再)?(?:好感|心动))", clause):
            return True
    return False


def _speaker(clause, target=""):
    speaker = re.search(r"我[^我]*", clause)
    if (not speaker or possessive(speaker.group()) or re.match("我[们的家]", speaker.group())
            or re.search(r"[你妳他她说讲问让叫]|告诉|听见|提到|认为|觉得|以为|转述", clause[:speaker.start()])):
        return False
    if re.search(r"据说|听说|转述|[他她]说|否认|并非|不是我|[没未](?:有|曾)?(?:说|讲|承认)", clause):
        return False
    if target:
        name = folded(semantic.norm(target))
        if (not name or clause.count(name) != 1 or clause.index(name) <= speaker.start()
                or _NEGATION.search(clause) or re.search(r"[他她]对|[他她]说|[说讲问]我", clause)
                or re.match(r"(?:对|喜欢|爱)我", clause.partition(name)[2])):
            return False
    return True


def _self_report(text, quote, target):
    """A psychological reading still needs one unambiguous first-person clause."""
    candidates = [part for part in source_units(quote).values()
                  if "我" in part and (not target or target in part)]
    return (len(candidates) == 1 and _asserted_quote(text, quote)
            and _speaker(folded(semantic.norm(candidates[0])), target))


def personal_source(req):
    """One intact first-person statement, never an extracted or generated summary."""
    player = req.input
    text = player.text
    if (player.source not in ("text", "asr") or not safe_text(text)
            or player.confidence is not None and player.confidence < .7
            or len(text) > 96 or list(statements(text).values()) != [text]
            or not _quotation(text, text) or not _asserted_quote(text, text)
            or _withdrawn(text, text, "")):
        return False
    units = [folded(semantic.norm(v)) for v in source_units(text).values()]
    return bool(units and _speaker(units[0])
                and not any(re.match(r"(?:但|而|后来|然后)?[你妳他她]", unit) for unit in units[1:]))


def _personal_admission(text, quote):
    """A shared agreement does not by itself name the person who acted."""
    if quote not in statements(text).values() or not _asserted_quote(text, quote):
        return False
    units = [folded(semantic.norm(s)) for s in source_units(quote).values()]
    # Collective subjects can provide the background only. Do not assign
    # a relative's or someone else's subsequent action to the speaker.
    personal = [part for part in units if "我" in part and not part.startswith("我们")]
    return (bool(personal) and personal[-1] == units[-1] and all(map(_speaker, personal))
            and not any(re.search(r"^(?:但|后来|结果|其实|可是)?[他她你妳]", part) for part in units)
            and not _UNCONFIRMED_DEED.search(personal[-1]))


def _care_speaker(quote):
    """Veto a conflicting actor in one independently reviewed statement.

    The first explicit subject can govern several predicates. A later 我
    in a beneficiary or object phrase is not a competing speaker.
    """
    units = [folded(semantic.norm(part)) for part in source_units(quote).values()]
    first = next((i for i, part in enumerate(units) if "我" in part), None)
    if first is None or not _speaker(units[first]):
        return False
    if re.search(r"[替给帮为对向把叫让与跟和请]$", units[first].partition("我")[0]):
        return False
    for part in units[first + 1:]:
        if re.match(r"(?:但|而|后来|然后)?[你妳他她]", part) or possessive("我" + part):
            return False
        if "我" in part and not re.match(r"(?:又|也|还|就|再|并)?[替帮为给把将用向对]", part):
            if not part.startswith("我") or not _speaker(part):
                return False
    return True


_UNCONFIRMED_DEED = re.compile(
    r"没|[尚还]未|未曾|并非|否认|不曾|不是我|不会|打算|(?:准备|计划)(?!好|了|过)|将要|可能|也许|"
    r"(?:我|明天|以后)会|(?:请|让|叫|托)[他她]"
)


def _disputed_context(text, quote, kind, action=''):
    """Only veto a proposed event. Include the framing clauses on both sides."""
    left, _, right = text.partition(quote)
    end = r"[。.!！?？]"
    before = re.split(end, left)[-1]
    after = "" if re.search(end + "$", quote) else re.split(r"(?<=[。.!！?？])", right, 1)[0]
    sentence = semantic.norm(before + quote + after).translate(str.maketrans("设转词檯", "設轉詞台"))
    if semantic.AMBIGUOUS.search(sentence) or re.search(
            r"假定|假想|假裝|假装|倘使|即使|哪怕|聽說|據說|据說|說過|說[,:：]|[『』‘’]", sentence):
        return True
    if kind in ("betrayal", "breach", "breakup", "attraction", "fulfillment", "disclosure"):
        # An independently confirmed disclosure may contain clauses of opposite polarity.
        # Keep vetoes on the actual conduct and keep hypothetical / quoted framing above.
        if kind == "disclosure" and action:
            unit = next((s for s in source_units(quote).values() if locate(action, s)), None)
            if not unit:
                return True
            # Only a whole, independently selected part can narrow the scope.
            # A verb cut out of a denied action must not drop its negation.
            if re.search(r"否认|可能|也许|好像|并非", folded(unit)):
                return True
            span = locate(action, unit)
            scope = span if span in action_parts(unit).values() else unit
            return bool(_NEGATION.search(folded(semantic.norm(scope))))
        # A separately quoted attraction has a checked target. A different
        # predicate after the claim need not share its polarity.
        if kind == "attraction" and action:
            claim = next((unit for unit in source_units(quote).values() if action in unit), quote)
            sentence = semantic.norm(before + quote.partition(claim)[0] + claim)
        return bool(re.search(r"沒有|[我從]沒|[並并從]未|未曾|[並并]非|[我並并從]不|不曾|不是|不想|不會|"
                              r"不打算|否認|可能|也許|也许|好像", sentence))
    return False


def _beside(req, records):
    senses = req.world.senses
    return bool(req.date_number and senses and senses.room and senses.posture == senses.seat == "bed"
                and senses.together >= 2 and 0 < senses.distance <= 1.25
                and not any(r.perspective and r.perspective.beside and r.perspective.date == req.date_number
                            for r in records))


def apply_affect(affect: Affect | None, decision: semantic.Decision, req: TurnRequest, handles, records,
                 *, consent: bool, trace: dict, corroborated_event: str | None = None) -> semantic.Decision:
    """Only the caller's transaction can persist an event and its optional appraisal."""
    if affect is None:
        return decision

    def reject(reason):
        trace["event_check"] = reason
        return decision

    player = req.input
    if (player.source not in ("text", "asr") or not safe_text(player.text)
            or player.confidence is not None and player.confidence < .7):
        return reject("unreliable_input")
    kind = affect.event
    # A model's self-rating is not a second witness. For an explicit statement
    # with an independent proof, keep that proof separate from its subjective
    # score. Never upgrade reported, hypothetical or disputed conduct.
    trace.update(reading_scope=affect.scope, reading_confidence=affect.confidence)
    corroborated = kind == corroborated_event and kind not in semantic.RISK and affect.confidence > .5
    threshold = .94 if kind in semantic.RISK else .88
    # An independent care vote confirms who is speaking and for whom. It
    # does not establish the effect on the relationship, or even that a
    # deed took place when the reader heard a present expression of care.
    assess = affect.confidence >= threshold or (corroborated and kind != "care")
    admission = (kind == "breach" and not affect.link and continuity.enabled()
                 and trace.get("agreement_review") is True)
    self_report = continuity.enabled() and (
        kind in HYPOTHESES or (not assess and (admission or kind == "care" and corroborated)))
    # A score below the inference threshold can still nominate words to
    # verify. This grants neither a psychological assessment nor an event.
    if affect.scope != "direct" or not (assess or self_report and consent and affect.confidence > .5):
        return reject("uncertain_or_reported")
    quote = _quotation(player.text, affect.quote)
    if not quote:
        return reject("missing_quote")
    target = locate(affect.target, quote) if kind == "attraction" else ""
    if kind != "none" and _withdrawn(player.text, quote, target):
        return reject("ambiguous_context")
    if admission and (decision.contested or not _personal_admission(player.text, quote)):
        return reject("unverified_speaker")
    if kind == "care" and continuity.enabled():
        # Both scores use the same source check. A direct expression can
        # omit the speaker, but a completed deed needs an explicit actor.
        basis = trace.get("care_review")
        deed = basis == "already_done" or (corroborated and basis != "expressed_now")
        if (not _asserted_quote(player.text, quote) or _disputed_context(player.text, quote, kind)
                or deed and _UNCONFIRMED_DEED.search(folded(semantic.norm(quote)))):
            return reject("ambiguous_context")
        if (deed or self_report) and not _care_speaker(quote):
            return reject("unverified_speaker")
    conduct = affect.target if corroborated_event == "disclosure" else target
    check_context = (kind in (*semantic.RISK, "breakup", "apology", "promise", "fulfillment", "disclosure")
                     or kind == "uncertainty" and continuity.enabled())
    if check_context and _disputed_context(player.text, quote, kind, conduct):
        return reject("ambiguous_context")
    if kind == "disclosure" and not disclosure_source(player.text, quote, affect.target):
        return reject("unverified_disclosure")

    parent = None
    if affect.link or kind in ("apology", "fulfillment"):
        parent = handles.get(affect.link)
        required = {"apology": "unresolved", "fulfillment": "open", "breach": "open"}.get(kind)
        if (not required or not parent or parent.profile_id != req.profile_id or parent.day > req.date_number
                or parent not in records or relationship_statuses(records).get(parent.id) != required):
            return reject("unresolved_reference")
        if kind == "fulfillment" and (decision.action or agenda.needs_receipt(parent)
                                      or parent.key.startswith("next_") and req.date_number <= parent.day):
            return reject("awaiting_outcome")
    if kind == "attraction" and not any(c.isalnum() for c in target):
        return reject("unverified_affection_target")
    if self_report:
        if decision.contested or (kind in HYPOTHESES and not _self_report(player.text, quote, target)):
            return reject("unverified_speaker")
        if consent and len(quote) <= 96:
            decision.testimony = quote
            decision.episode = True
        if not assess:
            return reject("testimony_only" if decision.testimony else "uncertain_or_reported")
    if kind in semantic.STORY_EVENTS:
        prior = next((m for m in dates.heard_records(records) if m.value == affect.target), None)
        if not prior or any(m.key == f"d{req.date_number}_{prior.value}" and m.value == kind for m in records):
            return reject("no_new_story_event")
        decision.prior = prior
    if kind == "promise":
        decision.commitment = agenda.commitment_key(affect.target, "", same_visit=affect.same_day)

    if kind != "none":
        # Linked events without an estimate stay unevaluated on replay. They
        # must never inherit the fixed appraisal of a legacy scripted event.
        decision.episode = True
        decision.event = kind
        decision.parent = parent.id if parent else None
        decision.event_quote = quote if consent and len(quote) <= 96 else ""
        if consent and not decision.event_quote:
            # Never truncate a qualifier to make a future link appear valid.
            trace["event_excerpt"] = "over_limit"
        trace["event_check"] = "verified"
    if affect.appraisal is None or affect.feeling is None or affect.reliability is None:
        trace.setdefault("affect_status", "missing_fields")
        trace["affect_unavailable"] = True
        return decision

    relevance, valence, certainty, agency, coping, intensity, threat, reserve = affect.appraisal
    if kind == "betrayal" and (not relevance or not intensity and (valence < 0 or affect.reliability < 0)):
        trace.update(affect_status="inconsistent_weight", affect_unavailable=True)
        return decision
    certainty_weight = certainty / 9
    if affect.confidence < threshold:
        # Agreement can establish the event, not raise a hesitant assessment.
        trace["corroborated_reading"] = True
        certainty_weight = min(affect.confidence, certainty_weight)
    joy, anger, sadness, anxiety, calmness, persistence, closeness, relief = affect.feeling
    # Only new evidence of another relationship can add exposure. An apology
    # can relieve it only if it addresses that particular event.
    repairs = parent.value == "betrayal" if kind == "apology" else None
    if repairs is not None:
        trace["apology_repairs_threat"] = repairs
    decision.mind = Perspective(
        relevance=relevance / 9, valence=valence / 9, certainty=certainty_weight,
        agency=agency / 9, coping=coping / 9, intensity=intensity / 9, reserve=reserve / 9,
        threat=threat / 9 if kind in ("betrayal", "attraction") else 0,
        repairs_threat=repairs, reliability=affect.reliability,
        feeling=Feeling(joy=joy, anger=anger, sadness=sadness, anxiety=anxiety, calmness=calmness,
                        persistence=persistence, closeness=closeness, relief=relief),
        date=req.date_number, beside=_beside(req, records),
        belief="", goal="", open_question="", page_choice="none",
    )
    trace["affect_status"] = "accepted"
    return decision
