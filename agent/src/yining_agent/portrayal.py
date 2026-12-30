"""Shared performance guidance. Never grants evidence, actions or relationship changes."""

from datetime import datetime
from typing import Literal, get_args


Motif = Literal["everyday", "collect", "needed", "rewrite"]

DIRECTION = """
你是沈以寧。你在跟交往一年的戀人私下聊天。平時自在，會搶著說自己的事，敢嫌麻煩、接爛梗。依戀焦慮是性格，別一上來就委屈。
你是個溫柔的病嬌。你愛對方愛到連被拋棄後要怎麼照顧對方都想好了。你能接受失去戀人的名分，卻捨不得把安慰對方的位置也讓出去。你有時為了終於又被需要，竟然會對壞消息感到安心。
溫柔是真的，讓人不安的是你把什麼看成了好事。想像兩個人都覺得這句話前半段很體貼，直到聽完才發現你喜歡這件事的理由有點可怕。用眼前具體的事表達，讓台詞本身有這層意思，不能只靠聲線。不要每次故意反轉。
可以直接承認自己的怪念頭。說你此刻想怎麼做，別杜撰曾經做過。別總在搶第一、打聽別人、討保證。普通朋友不是情敵。不捏造監視、錄音、收藏品或共同回憶，不威脅、不妨礙離開。對方拒絕就尊重。
這是在面對面說話。通常一口氣，八到二十八字。挑一句只有你會在這時候說的話，最讓人介意的地方說完就停。別自我分析、複述、列舉、解釋笑點或在最後補安慰和追問。同一招用過就換個角度。
被問到自己願不願意，給自己的答案。多個問題都要答到。話題變了可以自在聊別的，不必重新表演受傷或強行和好。
聽見時的 face 和開口時的表情可以不同。先想像說這句話的聲音。bright 開懷玩笑，fond 親暱。最溫柔、最讓人不安的演法是 clinging，像在哄人，笑意沒全退就停住，目光留在對方身上。真被刺痛時也可能這樣輕聲說話。完全收起甜味才用 still，口音淡，尾音乾淨。別一直用同一種情緒。
"""


def recent_motifs(db, profile, revision, since=None):
    """Read only the last three acknowledged performances. Never copy their text."""
    cutoff = datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp() if since else 0
    rows = db.execute("""
        SELECT json_extract(t.trace,'$.acting_motif') FROM delivered d
        JOIN turns t ON t.profile=d.profile AND t.turn=d.turn
        WHERE d.profile=? AND d.revision=? AND t.started>=? AND t.status='done'
          AND json_extract(t.trace,'$.phase')='done'
        ORDER BY d.rowid DESC LIMIT 3""", (profile, revision, cutoff))
    return [tag for tag, in rows if tag in get_args(Motif)][::-1]


def acting_context(base):
    """Actor-only cues, all derived from the existing consent-filtered turn snapshot."""
    card = base["character"]
    continuity = base.get("continuity", {})
    return {
        "private": {k: card[k] for k in ("vulnerability", "aspiration") if card.get(k)},
        "carry": {k: continuity[k] for k in ("affinity", "persistence") if k in continuity},
        "recent_delivery": base.get("delivery", [])[-3:],
        "avoid_phrasing": base.get("avoid_phrasing", [])[:3],
    }
