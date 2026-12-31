"""Small, revocable intentions over delivered turns and still-visible evidence.

The actor chooses a disposition, never a quotation, an owner or a deadline.
Rebuild the view at each snapshot so a deleted, expired or corrected source
cannot survive in a separate summary. Only local handles leave this module.
"""
from datetime import datetime
import json
import os
from typing import Literal, get_args

from . import agenda
from .memory.anchors import folded
from .memory.retrieval import _tokens
from .story import ACTIVE


Interest = Literal["none", "curious", "share", "reconnect"]


def enabled():
    return os.getenv("YINING_AGENT_RUNTIME") == "continuity"


def bind_interest(db, store, req, decision, trace):
    """Pin once at commit. Never guess later from the surviving siblings of a claim."""
    wish = trace.pop("proposed_interest", "none")
    if wish == "none" or wish not in get_args(Interest):
        return
    if decision.links:
        anchors = decision.links
    else:
        anchors = [m.id for m in store.turn_records(db, req.profile_id, req.session_id, req.turn_id)
                   if m.status == "active" and m.kind in ("note", "preference", "relationship")]
    if len(anchors) == 1:
        trace["interest"] = dict(wish=wish, anchor=anchors[0])


def delivered_context(db, req, book, expiry):
    """A later acknowledged use consumes the interest, even on a different visit.

    Keep the date of the last *heard* mention separately. Talking about
    something and resolving it are different, as are a draft and a delivery.
    """
    visible = {m.id: key for key, m in book.eligible("current", 0).items()
               if m.status == "active" and 0 < book.evidence[key].get("day", 0) <= book.day}
    if not visible:
        return [], {}
    # Resolved events can still answer questions. Remember their last use
    # without reviving any wish to bring them up again.
    live = {key: ref for key, ref in visible.items()
            if book.evidence[ref].get("status") not in ("acknowledged", "closed")}
    cutoff = datetime.fromisoformat(expiry.replace("Z", "+00:00")).timestamp() if expiry else 0
    # The receipt index is bounded. Read neither old dialogue nor raw player input.
    rows = db.execute("""
        SELECT t.date_number, json_extract(t.trace,'$.interest'), json_extract(t.plan,'$.memory_refs')
          FROM delivered d JOIN turns t ON t.profile=d.profile AND t.turn=d.turn
         WHERE d.profile=? AND d.revision=? AND t.status IN ('done','closed') AND t.started>=?
           AND json_extract(t.trace,'$.phase')='done' AND t.date_number BETWEEN 1 AND ?
         ORDER BY t.rowid DESC LIMIT 24""",
        (req.profile_id, ACTIVE.get()[0].revision, cutoff, book.day))
    result, seen, mentioned = [], set(), {}
    for day, raw, used in rows:
        if raw and len(result) < 3:
            item = json.loads(raw)
            anchor = item["anchor"]
            if anchor in live and anchor not in seen:
                result.append(dict(wish=item["wish"], ref=live[anchor], since=day))
            seen.add(anchor)
        for key in json.loads(used or "[]"):
            seen.add(key)
            if key in visible:
                mentioned.setdefault(visible[key], day)
    return result, mentioned


def choices(feedback):
    """Silence conveys no new consent. Keep a free turn for the player."""
    if feedback.get("space_requested"):
        return "space"
    contact = feedback.get("last_spoken")
    if not contact:
        return "open"
    if contact["delivery"] == "pending":
        return "playing"
    if not contact["later_inputs"] and not feedback.get("changed"):
        return "await_player"
    return "open"


def associations(evidence, eligible, text, previous, objects):
    """Rank topical clues without making an answer or inferring an owner.

    A visible name or the last player's topic can disambiguate a short follow-up.
    Match properties separately, never a sibling's quote or a generated reply.
    """
    def terms(value):
        return {w for w in _tokens(folded(value)) if len(w) > 1}

    current, last = terms(text), terms(previous)
    room = set().union(*(terms(name) for name in objects))
    if not (current or last or room):
        return []
    ranked = []
    for ref in eligible:
        item = evidence[ref]
        if item.get("attribute") and item.get("value"):
            fields = ("subject", "attribute", "value")
        else:
            fields = ("subject", "attribute", "source")
        words = set().union(*(terms(item[k]) for k in fields if item.get(k)))
        hits = len(words & current), len(words & room), len(words & last)
        if any(hits):
            ranked.append((hits, ref))
    # Keep the existing directory order on ties, including its owner diversity.
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [ref for _, ref in ranked[:3]]


def _salience(mind, age):
    """Attention only. A day passing never edits an appraisal or an incident."""
    if not mind or not mind.feeling:
        return 0.
    # A strong, enduring experience loses priority more slowly. Use the
    # original assessment, not how often some retrieval task inspected it.
    half_life = 1 + (mind.feeling.persistence or 0) / 3
    return mind.intensity * mind.relevance * 2 ** (-age / half_life)


def concerns(book, eligible, mentioned, related):
    """Link current choices to live accounts and the then-felt impulse.

    Only the source can support speech. A bare feeling cannot name a cause.
    Keep an explicit later development beside its source when available;
    neither a mention nor the passage of time repairs an unresolved issue.
    """
    events = {k: book.evidence[k] for k in eligible
              if book.evidence[k].get("event") and book.evidence[k].get("source")
              and 0 < book.evidence[k].get("day", 0) <= book.day}
    if not events:
        return []
    impressions = {(m.session_id, m.turn_id): m.perspective for m in book.rows
                   if m.status == "active" and m.perspective and m.perspective.feeling}
    ranked = []
    for ref, item in events.items():
        record = eligible[ref]
        mind = impressions.get((record.session_id, record.turn_id))
        if mind and mind.date != item["day"]:
            mind = None
        pending = item["status"] in ("unresolved", "open")
        linked = [k for k in item.get("parents", ()) if k in events]
        age = book.day - item["day"]
        impact = _salience(mind, age)
        # One point on the original nine-point scale is the floor for an
        # older, otherwise unrelated experience. Do not revive closed matters.
        enduring = impact >= 1/9 and item["status"] not in ("closed", "acknowledged")
        if not (pending or linked or ref in related or age <= 1 or enduring):
            continue
        concern = dict(ref=ref, status=item["status"])
        if linked:
            concern["responds_to"] = linked
        if ref in mentioned:
            concern["last_said"] = mentioned[ref]
        if mind:
            concern.update(then_closeness=mind.feeling.closeness, reserve=round(mind.reserve, 2))
        # Do not let an often repeated subject crowd out every quieter one.
        # A direct cue or an open obligation retains its priority.
        rank = (ref in related, pending, bool(linked), mentioned.get(ref) != book.day,
                impact, item["day"], item.get("order", 0))
        ranked.append((rank, concern))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [concern for _, concern in ranked[:3]]


def project(book, threads, carry, scene, text, recent, mentioned):
    """Shared context for conversation and spontaneous behaviour, never new evidence."""
    attention = carry.get("attention")
    if attention is None:
        attention = agenda.attention(book)
    senses = scene["senses"]
    targets = {scene.get("pointing"), senses.get("held"), senses.get("focus"), senses.get("partner_held")}
    eligible = book.eligible("current", 0)
    situated = [ref for ref in eligible
                if book.evidence[ref].get("target") and book.evidence[ref]["target"] in targets]
    if situated:
        attention = dict(attention, in_view=situated[:3])
    objects = [o["name"] for o in scene["objects"] if o["id"] in targets and o.get("visible", True)]
    previous = next((row["player"] for row in reversed(recent) if row["player"]), "")
    related = associations(book.evidence, eligible, text, previous, objects)
    if related:
        attention = dict(attention, associated=related)
    stance = {k: carry[k] for k in ("affinity", "persistence")}
    matters = concerns(book, eligible, mentioned, related)
    if matters:
        stance["concerns"] = matters
    return dict(threads=threads, attention=attention, choices=choices(carry.get("feedback", {})),
                stance=stance)


def conversation_rhythm(recent):
    """Actor-only cues from adjacent completed exchanges. Never score or veto a line."""
    if len(recent) < 2:
        return []
    turns = recent[-2:]
    if any(t.get("pending") or t.get("cut") or not t.get("player") or not t.get("yining") for t in turns):
        return []
    cues = []
    if all(any(mark in t["yining"] for mark in "？?") for t in turns):
        cues.append("已經連著問了。這次有自己的話就說，別急著再問。")

    def echoes(turn):
        heard, said = folded(turn["player"]), folded(turn["yining"])[:8]
        return any(said[i:i+3] in heard for i in range(len(said) - 2))

    if all(echoes(t) for t in turns):
        cues.append("前兩次開頭都跟著對方的字眼走。這次從你自己的反應開始。")
    return cues


STANCE = """
stance.concerns 的 ref 是還在意的原話。then_closeness 是當時想靠近或退開，reserve 越高越藏著。last_said 是提過的日子，responds_to 連回原事。
留意對方這次哪裡不同。委屈就說哪裡難過、想讓對方怎麼做。看見好意或補救也有反應。道歉、原諒和重新信任可以不同步。
"""


GUIDE = """
你是沈以寧，台南來北京念書的視傳系大三女生。和交往一年的戀人面對面說話。你溫柔，很吃偏心這一套，也喜歡捉弄對方。
你愛畫畫，容易對奇怪的小細節上心。你有自己的生活和脾氣。喜歡就讓人知道，不樂意也直說。對方拒絕就放手。
"""


SPOKEN = """
讀完 recent，接最後一句 player。聽的是話裡那份心情。可以直接撒嬌、嫌棄、反駁。不要猜對方的動機或忙著給建議。
speech 只寫真正說出口的日常中文，用繁體。通常幾個字到二十來字。把重複對方話尾的開頭省掉，說完不用補問句。
真在意的事可以多講幾句。不要寫旁白、動作、引號包住的台詞或系統說明。
"""


INITIATIVE = """
先看 recent 裡自己已經說完的話。若只想重複剛才的答覆、邀請或問題，讓這一刻安靜下來。沉默不代表對方沒聽見。
continuity.threads 記著自己曾想接續的事。curious 想知道後續、share 想分享、reconnect 想再靠近。
看現在的機會、關係、對方是否接話，再決定值不值得提。能等，能做自己的事。ref 只指向 evidence，
statement 只證明玩家當時說過。心願不能證明事情發生、對方同意或授權行動。提了往事要列出對應 refs。
若 stance.concerns 有和今天相見有關的心事，優先考慮還沒說過的。last_said 是已經親口提到的日子，不必反覆追問。對方想安靜就給空間。
"""
