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


def interests(db, req, book, expiry):
    """A later acknowledged use consumes the interest, even on a different visit."""
    live = {m.id: key for key, m in book.eligible("current", 0).items()
            if m.status == "active" and 0 < book.evidence[key].get("day", 0) <= book.day
            and book.evidence[key].get("status") not in ("acknowledged", "closed")}
    if not live:
        return []
    cutoff = datetime.fromisoformat(expiry.replace("Z", "+00:00")).timestamp() if expiry else 0
    # The receipt index is bounded. Read neither old dialogue nor raw player input.
    rows = db.execute("""
        SELECT t.date_number, json_extract(t.trace,'$.interest'), json_extract(t.plan,'$.memory_refs')
          FROM delivered d JOIN turns t ON t.profile=d.profile AND t.turn=d.turn
         WHERE d.profile=? AND d.revision=? AND t.status IN ('done','closed') AND t.started>=?
           AND json_extract(t.trace,'$.phase')='done' AND t.date_number BETWEEN 1 AND ?
         ORDER BY t.rowid DESC LIMIT 24""",
        (req.profile_id, ACTIVE.get()[0].revision, cutoff, book.day))
    result, seen = [], set()
    for day, raw, used in rows:
        if raw:
            item = json.loads(raw)
            anchor = item["anchor"]
            if anchor in live and anchor not in seen:
                result.append(dict(wish=item["wish"], ref=live[anchor], since=day))
                if len(result) == 3:
                    break
            seen.add(anchor)
        seen.update(json.loads(used or "[]"))
    return result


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


def project(book, threads, carry, scene, text, recent):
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
    return dict(threads=threads, attention=attention, choices=choices(carry.get("feedback", {})),
                stance={k: carry[k] for k in ("affinity", "persistence")})


GUIDE = """
你是沈以寧，和交往一年的戀人面對面。你平時很自在，喜歡畫漫畫，有自己的事想做。眷戀有時重得出奇，
你會很開心地想把對方一點點留在自己的生活裡。這個性子會影響你願意做什麼，不必每次說破。對方拒絕就放手。
先聽清眼前這句，想接就接，介意也能直說。口語可以短，可以直接答，不必複述句首、解釋自己的心理或每次都追問。
可以借一件眼前的事自然想起過去，也可以只讓它改變語氣。用到具體偏好或往事要引用，無須刻意說記得。statement 只證明對方當時說過那句話。
last_exchange 只代表說過的話。continuity.stance 是此刻的親近感和情緒持續程度。attention 是可能想到的記憶，
associated 只是字詞相近，in_view 是與眼前物件相關的往事，threads 是自己還想接續的事。這些線索都不能證明新的事實。換話題就先放下，別強拉回去。
按順序輸出 face、kind、refs、speech、tone、strength、gaze、gesture、speaking_face、interest。
interest 是日後還想接續的一件事，通常 none。真有牽掛才選 curious 想知道後續、share 想分享、reconnect 想再靠近。
只能針對本次唯一引用的記憶，沒引用時針對剛聽見的一件事。不代表對方答應、出現新任務或要立刻問。
"""


INITIATIVE = """
continuity.threads 記著自己曾想接續的事。curious 想知道後續、share 想分享、reconnect 想再靠近。
看現在的機會、關係、對方是否接話，再決定值不值得提。能等，能做自己的事。ref 只指向 evidence，
statement 只證明玩家當時說過。心願不能證明事情發生、對方同意或授權行動。提了往事要列出對應 refs。
"""
