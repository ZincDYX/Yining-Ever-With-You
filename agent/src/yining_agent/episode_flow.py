"""Orchestration for live play. Validated input survives an unusable performance."""
import asyncio
import json
from dataclasses import dataclass
from time import perf_counter

import httpx
from pydantic import ValidationError

from . import acting, agenda, dates, episodes, grounding, interpret, live, perspective, semantic, working
from .contracts import Proposal
from .dialogue import check_pending, elapsed
from .memory.context import directory
from .planning import validate
from .providers import layers
from .story import ACTIVE, norm


class Delivery(acting.Performance):
    task: str = ""


@dataclass
class Confirmed:
    decision: semantic.Decision | None = None
    evidence: tuple = ()


def snapshot(dialogue, req, trace):
    core = dialogue.core
    blind = core.mode == "NoMemory"
    consent = core.provider.notes and not blind
    text = req.input.text.strip() if req.input.source in ("text", "asr") else ""
    if text and (not acting.safe_text(text) or (req.input.confidence is not None and req.input.confidence < .7)):
        raise ValueError("unreliable_input")
    history, immediate = (dict(recent=[], earlier=[]), None) if blind else dialogue.working.view(req)
    with core.store.transaction() as db:
        check_pending(db, req)
        now = core.store.now()
        rows = [] if blind else core.store.list(db, req.profile_id, history=True)
        current = [m for m in rows if m.status in ("active", "unconfirmed")]
        state = core.psy.updater.initial(now) if blind else core.psy.state(db, req.profile_id)
        scene = semantic.scene(req, current, now)
        query = text + " " + scene.get("pointing", "") if scene.get("pointing") else text
        book = directory(db, req.profile_id, rows, query, req.date_number, consent, now)
        previous, avoid = working.phrasing(db, req) if consent else ([], [])
    scene["senses"] = req.world.senses.model_dump()
    scene["comic"] = dict(edition=dates.edition(current, req.date_number),
                          pages=list(ACTIVE.get()[0].staging.pages))
    arc, _ = working.relationship_arc(current, req.date_number, consent)
    impressions = [m.perspective for m in current if m.perspective and m.perspective.feeling]
    continuity = dict(arc=arc, intentions=working.intentions(current, immediate, consent),
                      opportunities=agenda.project(book.goals, req.date_number),
                      affinity=round(state.affinity, 3), persistence=round(state.persistence, 3),
                      recent_changes=[dict(day=p.date, feeling=p.feeling.model_dump()) for p in impressions[:3]])
    packet = dict(scene=scene, state=layers(state), continuity=continuity, evidence=book.evidence,
                  recent=history["recent"], earlier=history["earlier"], player=text, notes=consent)
    trace.update(window=len(history["recent"]), pool_size=len(book.handles), embodied=True,
                 retriever="episode_directory", agenda_size=len(book.goals), notes=consent)
    return book, packet, previous, avoid, now


async def request(model, instruction, packet, limit, *, stream=False):
    job = live.payload(model, instruction, packet, limit)
    job["response_format"] = {"type": "json_object"}
    if stream:
        return "".join([part async for part in model.events(job)])
    return await model._complete(job)


async def read_input(model, packet, trace, recovery=""):
    started = perf_counter()
    system = episodes.READ + recovery
    for attempt in range(2):
        raw = await request(model, system, packet, 670)
        try:
            result = episodes.decode(raw, trace)
            bound = grounding.bounds(packet["player"])
            if result.recall and result.period == "current" and bound == "former":
                result = result.model_copy(update={"period": "former"})
                trace["time_bound_adjusted"] = True
            trace["interpret_ms"] = elapsed(started)
            return result
        except ValueError as exc:
            if attempt:
                raise ValueError("invalid_reading") from None
            loc = (exc.errors(include_input=False, include_context=False, include_url=False)[0]["loc"]
                   if isinstance(exc, ValidationError) else ())
            field = loc[0] if loc and loc[0] in episodes.Reading.model_fields else "structure"
            trace["reading_retry_field"] = field
            system = episodes.READ + f"\n從原文重新獨立解讀，留意 {field} 的格式，所有欄位都要有。"


async def perform(provider, packet, trace):
    start = perf_counter()
    view = perspective.actor(packet)
    system = episodes.SPEAK
    if packet["scene"]["source"] == "ambient":
        system = episodes.INITIATIVE
        view["initiative"] = packet["initiative"]
    raw = await request(provider, system, view, 360, stream=True)
    trace["response_ms"] = elapsed(start)
    result = json.loads(raw)
    if isinstance(result, dict):
        # Normalize only an unambiguous handle, discard any generated quotation.
        if isinstance(result.get("refs"), list):
            result["refs"] = [next(iter(x)) if isinstance(x, dict) and len(x) == 1 else x
                              for x in result["refs"]]
    return interpret.performance(Delivery, result)


def checked_references(p, read, book, packet):
    eligible = book.eligible(read.period, read.day)
    if not p:
        return "missing"
    if not set(p.refs) <= eligible.keys() or len(p.refs) > 6:
        return "time"
    if read.recall:
        if (set(read.select) & eligible_packet(packet, book, read).keys()) - set(p.refs):
            return "missing"
        if any(book.ambiguous(packet["player"], eligible[h]) for h in p.refs):
            return "owner"
    if p.task and p.task not in book.goals:
        return "unsupported"
    if p.move not in ("watch", "wait") and (not p.speech.strip() or len(p.speech) > 135
                                            or not acting.safe_text(p.speech)):
        return "unsupported"
    if packet["player"] and p.move != "speak":
        return "ooc"
    if p.move == "offer" and packet["scene"]["source"] != "ambient":
        return "ooc"
    if p.move in ("watch", "wait") and (p.speech or p.refs):
        return "unsupported"
    return ""


def eligible_packet(packet, book, read):
    allowed = book.eligible(read.period, read.day)
    return {h: v for h, v in book.evidence.items()
            if h in allowed and not book.ambiguous(packet["player"], allowed[h])}


async def assess(model, base, book, read, p, trace):
    start = perf_counter()
    review = perspective.review(base, book, read, p, eligible_packet(base, book, read))
    try:
        system = episodes.REVIEW
        if base["scene"]["source"] == "ambient":
            system += "\n環境觀察沒有玩家的問題，安靜與移動都是完整的反應。無言時 grounded=present。"
        if read.event != "none":
            # Show both possible labels. The proposal is a closed enum, never player text.
            system += (f"\n待核事件為 {read.event}。event 只能填 {read.event} 或 none。"
                       "請以玩家這次的原話為準，確認的是發言事實，不是未來一定會發生。")
        for attempt in range(2):
            data = await request(model, system, review, 200)
            try:
                return episodes.Judgment.model_validate_json(data)
            except ValidationError:
                system += "\n請重判，event 是事件代號，speech 是核驗代號。請逐欄核對型別。"
                trace["invalid_judgment"] = True
                if attempt:
                    raise ValueError("invalid_judgment") from None
    finally:
        trace["verify_ms"] = round(trace.get("verify_ms", 0) + elapsed(start), 1)


def ready_for_voice(core, line, read, previous=None):
    if not line or not line.speech or not core.preview or not acting.safe_text(line.speech):
        return None
    direction = acting.direct(line, None)
    direction["rate"] = round(1 - .12 * min(1., max(0., read.appraisal[-1] / 9)), 3)
    return core.preview.start(live.prefix(line.speech), direction, reuse=previous)


def commit_performance(req, packet, book, decision, line, ticket, trace):
    """Only an approved utterance or observed action can progress a plan."""
    chosen = [book.handles[h] for h in dict.fromkeys(line.refs)]
    if decision.mind and decision.mind.progress == "pursue":
        goal = book.goals.get(line.task)
        if not goal or goal.source != decision.mind.task_ref or (not decision.action and not line.speech):
            decision.mind = decision.mind.model_copy(update=dict(progress="none", task_ref=""))
    trace.update(movement=line.movement, initiative=req.input.source == "ambient", presented=line.move)
    if line.gaze in {o["id"] for o in packet["scene"]["objects"]} | {"comic"}:
        trace["look"] = line.gaze
    elif line.movement == "approach":
        trace["movement"] = "stay"
    decision.direction = acting.direct(line, decision.mind)
    decision.preview = ticket
    decision.links = tuple(m.id for m in chosen)
    plan = Proposal(speech_before=line.speech or "…", memory_refs=list(decision.links),
                    actions=[decision.action] if decision.action else [])
    validate(req, plan, chosen)
    return plan, decision, chosen


def input_only(decision):
    """Retain approved input, never a failed draft, requested actuator or delivery."""
    from dataclasses import replace
    mind = decision.mind
    if mind and mind.progress == "pursue":
        mind = mind.model_copy(update={"progress": "defer"})
    return replace(decision, mind=mind, direction=None, links=(), preview=None, action=None)


async def run(dialogue, req, trace, confirmed):
    core = dialogue.core
    model = core.provider
    judge = model.reviewer or model
    started = perf_counter()
    book, packet, previous, avoid, now = snapshot(dialogue, req, trace)
    trace.update(phase="understand", retrieval_ms=elapsed(started), review_path="independent",
                 flow="episodes", repairs=0)
    card = acting.card()
    # Stage directions, scripted welcomes and conditional examples are not
    # memories. Keep personal style and canon, add props only when grounded.
    author = card.pop("author")
    card.pop("motive", None)
    card["author"] = {k: author[k] for k in ("meeting", "turning", "past", "repair") if k in author}
    base = dict(packet, character=card, avoid_phrasing=avoid)
    # Exclude authored examples and dialogue filler from the input analyst.
    # The actor still receives the full bounded conversation and character.
    reader = dict(evidence=book.evidence,
                  day=book.day, source=packet["scene"]["source"],
                  recent=packet["recent"][-2:], state=packet["state"],
                  continuity=packet["continuity"], senses=packet["scene"]["senses"],
                  objects=packet["scene"]["objects"], pointing=packet["scene"].get("pointing"),
                  player=packet["player"])
    # The speech request has no authority to change memory. A transport or schema
    # failure there still allows independent verification of the input.
    ambient = req.input.source == "ambient"
    if ambient:
        # No player is waiting for a spoken answer. Give the behavior planner
        # the current appraisal before it chooses silence, movement or speech.
        read = await read_input(model, reader, trace)
        base["initiative"] = dict(plan=read.plan, feeling=read.feeling, goal=read.mind[1])
        trace["policy"] = "initiative"
    voice = asyncio.create_task(perform(model, base, trace))
    try:
        if not ambient:
            read = await read_input(model, reader, trace)
        try:
            line = await asyncio.wait_for(voice, timeout=min(9., model.budget * .35))
        except (ValueError, TypeError, OSError, httpx.HTTPError, asyncio.TimeoutError):
            line = None
    finally:
        if not voice.done():
            voice.cancel()
        await asyncio.gather(voice, return_exceptions=True)
    trace["phase"] = "review"
    ticket = ready_for_voice(core, line, read)
    verdict = await assess(judge, base, book, read, line, trace)
    # Store the validated input separately, before any surface repair.
    decision = episodes.authorize(req, read, verdict, book, trace, packet["notes"], now)
    confirmed.decision = input_only(decision)
    confirmed.evidence = tuple(book.handles.values())
    gaps = ("unbound", "ambiguous", "unconfirmed")
    incomplete = (not verdict.coverage or trace.get("invalid_claims")
                  or any(s in gaps for s in trace["claims"]))
    if incomplete and packet["notes"] and packet["player"] and not trace.get("reading_retry_field"):
        trace["coverage_retry"] = True
        repair = dict(reader, recent=[], invalid=trace["claims"])
        new = await read_input(model, repair, trace,
                               "\n重新依 player 原話提取。每一組的主詞和值都是現在原文的連續字串，"
                               "親友用整個稱呼。一個事實只保留一個版本。不要重複或添加背景。")
        second = await assess(judge, base, book, new, line, trace)
        if second.coverage:
            details = {}
            revised = episodes.authorize(req, new, second, book, details, packet["notes"], now)
            if ((not decision.event or (decision.event, decision.parent) == (revised.event, revised.parent))
                    and (not decision.mind or revised.mind)
                    and set(decision.accepted).issubset(revised.accepted)):
                trace.update(details)
                read, verdict, decision = new, second, revised
                confirmed.decision = input_only(decision)
                trace.pop("incomplete_input", None)
    trace["phase"] = "deliver"
    trace["time_window"] = read.period
    for attempt in range(2):
        issue = checked_references(line, read, book, packet)
        if not issue and (verdict.grounded == "unsupported" or
                          (verdict.grounded == "memory" and not line.refs) or
                          (read.recall and not ambient and not line.refs and verdict.grounded != "unknown")):
            issue = "unsupported"
        if not issue and verdict.roles == "swapped":
            issue = "owner"
        if not issue and verdict.speech != "ok":
            issue = verdict.speech
        if not issue and (ambient or not read.recall) and line.speech and (
                norm(line.speech) == norm(packet["player"]) or working.repeated(line.speech, previous)):
            issue = "echo"
        if not issue:
            return commit_performance(req, packet, book, decision, line, ticket, trace)
        trace["speech_issue"] = issue
        if attempt:
            raise ValueError("review_" + issue)
        trace["repairs"] = 1
        correction = dict(base, evidence=eligible_packet(base, book, read),
                          objective=dict(period=read.period, day=read.day, event=decision.event,
                                         emotion=read.feeling, chosen=read.select, reason=issue),
                          revision="只用真實證據，沒依據就坦白不確定。不要照抄。換自然口氣接話。")
        if issue in ("time", "owner", "unsupported", "missing"):
            scoped = correction["evidence"]
            requested = {h: scoped[h] for h in read.select if h in scoped}
            correction.update(recent=[], earlier=[], evidence=requested or scoped,
                              revision="重看玩家原話。回答對方時，以寧稱對方為你。沒有對應證據只說不清楚。")
        line = await perform(model, correction, trace)
        ticket = ready_for_voice(core, line, read, ticket)
        verdict = await assess(judge, base, book, read, line, trace)
