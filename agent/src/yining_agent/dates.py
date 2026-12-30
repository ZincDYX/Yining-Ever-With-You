"""Explicit date boundaries and evidence-backed callbacks to earlier conversations."""
import re
from uuid import uuid4

from fastapi import HTTPException

from . import continuity
from .contracts import CATALOG, ROOM, RULES, Intent, Receipt
from .memory import MemoryRecord
from .memory.store import _write
from .memory.models import ObservedEvent
from .planning import CLARIFY, MISSING, allowed, reference, say
from .psychology.service import open_issues
from .story import ACTIVE, DATES, DateView, fingerprint, norm


def identity(db, profile):
    row = db.execute("SELECT display_name,gender,address_style FROM player_identity WHERE profile=?",
                     (profile,)).fetchone()
    if not row:
        return {}
    name, gender, style = row
    return dict(display_name=name, gender=gender, address_style=style,
                address=name[-1:] * 2 if style == "repeat" else name)


def set_identity(db, cmd):
    """Set once per save, in the same transaction as the date transition."""
    current = identity(db, cmd.profile_id)
    if current:
        if any(getattr(cmd, key) != current[key] for key in ("gender", "display_name", "address_style")):
            raise HTTPException(409, "identity_locked")
        return
    db.execute("INSERT INTO player_identity(profile,display_name,gender,address_style) VALUES(?,?,?,?)",
               (cmd.profile_id, cmd.display_name, cmd.gender, cmd.address_style))


def position(db, profile):
    row = db.execute("SELECT day,phase,ending FROM dates WHERE profile=?", (profile,)).fetchone()
    return tuple(row) if row else (0, "new", "")


def require_date(db, req):
    day, phase, _ = position(db, req.profile_id)
    if day != req.date_number or phase not in ("new", "playing") or (
            not day and req.input.source in ("point", "gaze")):
        raise HTTPException(409, "inactive_date")


def heard_records(records):
    return [m for m in records if m.kind == "relationship" and m.key == "heard" and m.value in DATES.objects
            and m.source_ref == fingerprint(m.value)]


def book_pending(records):
    return any(m.value == "promise" and m.key.removeprefix("next_") in (
        "book", "book_01", "book_02", "commitment") for m in open_issues(records))


def mood(state):
    a = state.affect
    return round(max(0, min(1, .5 + (a["joy"] + a["calmness"] - a["anger"] -
                    a["anxiety"] - a["sadness"] - a["negative_affect"]) / 4)), 3)


def discoveries(records):
    return {m.value for m in records if m.kind == "episode" and m.key in ("point", "gaze")
            and m.status == "active" and m.value in ROOM.details and ROOM.details[m.value].keepsake}


def outcome(state, records):
    """Evaluate at goodbye, never roll dice or reward closing/reopening a client."""
    trust = state.relationship["trust"]
    concern = max(state.relationship["cognitive_jealousy"], state.relationship["emotional_jealousy"])
    feeling = mood(state)
    today = []
    shared = False
    for m in records:
        if m.kind == "relationship" and m.value == "overnight":
            break
        if m.kind in ("relationship", "hypothesis"):
            today.append(m.value)
        shared |= m.kind == "episode" and bool(m.observation)
    recent = next((x for x in today if x in ("denial", "apology", "clarification", "breakup", "betrayal",
                                               "breach", "attraction", "mistake")), None)
    # A bounded display of unresolved threads can omit older serious events.
    unresolved = {m.value for m in open_issues(records) if m.value in ("breakup", "betrayal")}
    # A deliberate story branch. No elapsed-time, phrase or single-vote trigger.
    if (len(unresolved) == 2 and discoveries(records)
            and (feeling < .38 or concern > .35 or trust <= DATES.edge)):
        return "kept"
    if trust <= DATES.farewell:
        return "goodbye"
    if trust <= DATES.edge:
        return "edge"
    if unresolved:
        return "uneasy"
    if recent in ("denial", "apology", "clarification") and feeling > .38:
        return "repair"
    if feeling < .58 or concern > .35 or recent in ("attraction", "betrayal", "breach", "mistake"):
        return "uneasy"
    if trust >= DATES.close and feeling >= .7 and ("recall" in today or shared):
        return "warm"
    return "quiet"


def edition(records, day):
    return next((m.perspective.page_choice for m in records
                 if m.perspective and m.perspective.date < day
                 and m.perspective.page_choice != "none"), "original")


def snapshot(core, db, profile, *, view=None):
    BOOK, _, _, DATES = ACTIVE.get()
    day, phase, code = position(db, profile)
    blind = core.mode == "NoMemory"
    view = view or core.psy.snapshot(db, profile, blind=blind)
    records, state = view.current, view.state
    trust = state.relationship["trust"]
    known = heard_records(records)
    line = DATES.firstLine if day <= 1 else DATES.return_line
    if day > 1 and trust <= DATES.edge:
        line = DATES.fragile
    elif not blind and day > 1 and "return" not in BOOK.finals and book_pending(records):
        line = "上次說好一起看書，今天要挑一本嗎？想做別的也可以。"
    elif day > 1 and known and "return" not in BOOK.finals:
        line = "你來啦。還想聊聊之前提過的" + CATALOG[known[0].value].name + "嗎？"
    title = ""
    if code:
        title, line = (DATES.kept if code == "kept" else DATES.endings[code]).split("｜", 1)
        if code in ("quiet", "warm") and day == 1:
            read = any(m.kind == "episode" and m.key == "read_pages" and m.value == "comic"
                       for m in records)
            sendoff = BOOK.staging.goodbye_read if read else BOOK.staging.goodbye_unread
            if sendoff:
                line = sendoff
    # A consented utterance can matter even if its psychological reading abstained.
    heard = (continuity.enabled() and getattr(core.provider, "notes", False)
             and any(m.is_statement and m.event_quote and m.day == day - 1 for m in records))
    live = (day > 1 and phase == "playing" and (state.model_affect or heard)
            and core.mode == "FullSystem" and getattr(core.provider, "semantic", False))
    player = identity(db, profile)
    if phase == "playing" and day == 1 and player.get("address") and line:
        line = player["address"] + "，" + line
    return DateView(**player, window_arrival=BOOK.staging.window_arrival and day == 1,
                    affinity=round(state.affinity, 4), live_arrival=live,
                    edition=edition(records, day), day=day, phase=phase, opening=DATES.opening,
                    line="" if live else line, ending=title, cinematic=code == "kept",
                    emotion=state.active_emotion, trust=round(trust, 4), mood=mood(state),
                    concern=round(state.relationship["cognitive_jealousy"], 4),
                    linger=DATES.linger, stories=len({m.value for m in known}), revision=BOOK.revision)


def _read_comic(core, db, cmd):
    """An explicit visit receipt. No inferred comprehension, consent or promise."""
    stamp, ref = core.store.now(), uuid4().hex
    observed = ObservedEvent(event_id=ref, action_id=ref, actor="player", action="read_pages",
                             target_id="comic", participants=["player"], world_revision=cmd.day,
                             timestamp=stamp, source_kind=core.source)
    item = MemoryRecord(id=ref, profile_id=cmd.profile_id, session_id=cmd.session_id, turn_id=ref,
                        day=cmd.day, kind="episode", key="read_pages", value="comic",
                        content=f"第{cmd.day}次約會，玩家逐頁停留看過三頁畫稿，未表示是否讀懂或同意。",
                        source_kind=core.source, source_ref=ref, observation=observed, object_ids=["comic"],
                        created_at=stamp, updated_at=stamp, valid_from=stamp, confidence=1, importance=.8)
    _write(db, item, "ADD", cmd.session_id, ref)


def transition(core, db, cmd):
    p = cmd.profile_id
    day, phase, code = position(db, p)
    view = None
    if core.mode not in ("FullSystem", "NoMemory"):
        raise HTTPException(409, "date_requires_full_system")
    if cmd.day != day:
        raise HTTPException(409, "stale_day")
    db.execute("""UPDATE turns SET status='timed_out' WHERE profile=? AND status IN ('pending','acting')
                  AND started<?""", (p, core.store.now().timestamp() - RULES.turn_timeout_seconds))
    if db.execute("SELECT 1 FROM turns WHERE profile=? AND status IN ('pending','acting')", (p,)).fetchone():
        raise HTTPException(409, "turn_in_progress")
    if cmd.command == "identify" and day > 0:
        set_identity(db, cmd)
        return snapshot(core, db, p)
    if cmd.command == "start" and phase == "new":
        if cmd.gender:
            set_identity(db, cmd)
        day, phase = 1, "playing"
    elif cmd.command == "next" and phase == "ended":
        day, phase, code = day + 1, "playing", ""
        if core.mode == "FullSystem":
            # Capture the policy on this boundary. A subsequent change of runtime
            # must not reinterpret the entire save during a replay.
            topic = "calendar_rest" if continuity.enabled() else "calendar"
            core.psy.record(db, p, cmd.session_id, uuid4().hex, "", story_event="overnight", topic=topic)
    elif cmd.command == "end" and phase == "playing":
        if cmd.read_pages == 7 and core.mode == "FullSystem":
            _read_comic(core, db, cmd)
        view = core.psy.snapshot(db, p, blind=core.mode == "NoMemory")
        code = outcome(view.state, view.current)
        phase = "finished" if code in ("goodbye", "kept") else "ended"
    else:
        raise HTTPException(409, "invalid_date_transition")
    db.execute("INSERT OR REPLACE INTO dates VALUES(?,?,?,?)", (p, day, phase, code))
    return snapshot(core, db, p, view=view)


def heard(core, db, body):
    """The client confirms that the post-action line reached the end of playback."""
    _, _, _, DATES = ACTIVE.get()
    p = body.profile_id
    day, phase, _ = position(db, p)
    if phase != "playing":
        raise HTTPException(409, "not_playing")
    row = db.execute("""SELECT s.receipt FROM steps s JOIN turns t ON s.profile=t.profile AND s.turn=t.turn
                      WHERE t.profile=? AND t.session=? AND t.turn=? AND s.action=? AND s.state='succeeded'
                      AND t.status='done' AND t.date_number=?""",
                     (p, body.session_id, body.turn_id, body.action_id, day)).fetchone()
    if not row:
        raise HTTPException(409, "no_delivery")
    records = core.store.list(db, p)
    episode = next((m for m in records if m.observation and m.observation.action_id == body.action_id
                    and m.turn_id == body.turn_id and m.session_id == body.session_id), None)
    if not episode or episode.value not in DATES.objects:
        return {"heard": False}
    target = episode.value
    receipt = Receipt.model_validate_json(row[0])
    if receipt.reconciled or receipt.speech_after not in DATES.objects[target][:2]:
        return {"heard": False}
    # A new playback can bring an older object back into focus. Repeated
    # confirmations for the same action must not reorder the conversation.
    if not any(episode.id in m.related_event_ids for m in heard_records(records)):
        now = core.store.now()
        memory = MemoryRecord(id=uuid4().hex, profile_id=p, session_id=body.session_id, turn_id=body.turn_id,
                              kind="relationship", key="heard", value=target, content="以寧講過" + CATALOG[target].name + "的故事",
                              created_at=now, updated_at=now, valid_from=now, confidence=1, importance=.8,
                              source_kind="playback", source_ref=fingerprint(target),
                              related_event_ids=[episode.id], object_ids=[target])
        _write(db, memory, "ADD", body.session_id, body.turn_id)
    return {"heard": True}


def story_action(req, records, now):
    """Return a grounded proposal, optional appraisal and its topic evidence."""
    BOOK, HERO, SCENARIO, DATES = ACTIVE.get()
    s = norm(req.input.text)
    passive = req.input.source in ("gaze", "point")
    known = heard_records(records)
    if not passive:
        if re.fullmatch(r"(?:我記得|我記得你說|你說過)?(?:我們)?(?:在一起|交往)(?:多久了?|幾年了?|多長時間了?)[嗎呢?]*", s):
            return say(f"我們在一起{SCENARIO.relationship_duration}了呀。"), None, None
        identity = HERO.identity
        for pattern, value in [(r"你幾歲了?", str(identity.age) + "歲" if identity.age else None),
                               (r"你的?家鄉在哪[裡兒]?", identity.hometown),
                               (r"你做什麼工作", identity.occupation),
                               (r"你有什麼興趣", "、".join(HERO.interests))]:
            if value and re.fullmatch(pattern + r"[呀呢?]*", s):
                return say(value[:64]), None, None
        if s.rstrip("?") in ("你為什麼邀請我", "為什麼今天約我來") and "invite" in BOOK.finals:
            return say(BOOK.finals["invite"][:64]), None, None
        if s.rstrip("?") in ("我們怎麼認識的", "我們是怎麼認識的", "你還記得我們怎麼認識的嗎"):
            meeting = next((x for x in SCENARIO.canonical_backstory if re.search(
                "認識|初遇|第一次見|初見|初次見", norm(x))), None)
            if meeting:
                return say(meeting[:64]), None, None
            return say("這段我沒有把握。你怎麼記得的？"), None, None
        if s.rstrip("?") in ("後來呢", "然後呢", "接著呢", "可以多說一點嗎") and known:
            return say(DATES.objects[known[0].value][1]), None, None
        claim = re.sub(r"^(?:我記得(?:你說過?)?|你說過)[,，]?", "", s)
        for target, (_, _, correct, wrong) in DATES.objects.items():
            kind = "recall" if norm(correct) in (s, claim) else "mistake" if norm(wrong) in (s, claim) else None
            if kind:
                prior = next((m for m in known if m.value == target), None)
                if not prior:
                    return say("我好像還沒說過這件事耶，要聽它的故事嗎？"), None, None
                line = "你真的記得耶！" if kind == "recall" else "差一點點，你把細節記混啦。"
                return say(line + DATES.objects[target][0]), kind, prior
    target = reference(req, now)
    if not passive:
        explicit = [k for k in DATES.objects if norm(CATALOG[k].name) in s]
        names = "|".join(re.escape(norm(CATALOG[k].name)) for k in DATES.objects)
        subject = rf"(?:{names}|[這那](?:本書?|個|杯|盞燈?))"
        question = re.fullmatch(rf"(?:介紹一下|說說)?{subject}(?:是什麼|是誰送的|有什麼故事|的故事|哪來的|怎麼來的|是怎麼來的|誰送的)(?:呢|呀|啊)?\??", s)
        repeat = re.fullmatch(r"(?:我沒聽清楚?[,，]?)?(?:可以)?(?:請)?再(?:講|說)一次(?:嗎|好嗎)?\??", s)
        if not (question or repeat):
            return None, None, None
        if explicit:
            target = explicit[0]
        if repeat and known:
            target = known[0].value
        if not explicit and not repeat and target:
            if (("本" in s and not target.startswith("book_")) or
                    ("杯" in s and CATALOG.get(target) and CATALOG[target].category != "drink") or
                    ("盞" in s and target != "lamp_01")):
                return say(CLARIFY), None, None
    if target not in DATES.objects:
        return say(CLARIFY), None, None
    prior = next((m for m in known if m.value == target), None)
    if prior and not passive:
        if repeat:
            return say("當然可以。" + DATES.objects[target][0]), None, None
        return say("我說過一次啦，這次一起記住吧。" + DATES.objects[target][0]), "forgot", prior
    if not allowed(req, Intent(type="inspect", target_id=target)):
        return say(MISSING), None, None
    return say("你也注意到它啦？" if not prior else "又看到它了呀。", actions=[("inspect", target)]), None, None
