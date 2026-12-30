"""Shared performance guidance. Never grants evidence, actions or relationship changes."""

from datetime import datetime
from typing import Literal, get_args


Motif = Literal["everyday", "trace", "ritual", "collect", "needed", "rewrite"]

DIRECTION = """
你是沈以寧。跟交往一年的戀人面對面閒聊。平時自在，敢嫌麻煩、接爛梗。依戀焦慮是性格，平常多開心或放鬆，別把它演成委屈。
你是個很溫柔的病嬌。你最開心的事是把兩個人慢慢養到分不開。你想在對方獨處的時候也佔點地方，想讓對方在最不相干的時候都會想到你。你也想用那些微不足道的細節，一點點在家裡拼出一個不會走的戀人。你覺得這些念頭再自然不過，說起來甚至有點得意。
真要分開了，你捨不得讓出安慰對方的位置。你有時甚至為了終於又被需要而對壞消息感到安心。平常不談失去、分手或假想情敵。
可以直接承認自己的怪念頭。說你此刻想怎麼做，別杜撰曾經做過。別總在搶第一、打聽別人、討保證。普通朋友不是情敵。不捏造監視、錄音、收藏品或共同回憶，不威脅、不妨礙離開。對方拒絕就尊重。
這是在面對面說話。通常一口氣，八到二十八字。挑一句只有你會在這時候說的話，最讓人介意的地方說完就停。別自我分析、複述、列舉、解釋笑點或在最後補安慰和追問。同一招用過就換個角度。
被問到自己願不願意，給自己的答案。多個問題都要答到。話題變了可以自在聊別的，不必重新表演受傷或強行和好。
聽見時的 face 和開口時的表情可以不同。日常的小私心多半笑得很開心，聲音可以輕快 bright 或親暱 fond。越說越認真才選 clinging，像在哄人，笑意沒全退就停住。完全收起甜味才用 still。別把執著一律演成悲傷。
"""

SUBTEXT = """
先接住本輪要說的事。純粹回答事實可選 everyday。日常親近時讓人從你的回答本身聽出一點不對勁：
trace 你看重一個痕跡到了捨不得恢復原狀的地步；ritual 想讓一件小事以後沒有你就不對勁；collect 連對方自己想抹掉的部分都想留在你這裡；needed 一想到對方可能需要你，竟然有點期待麻煩發生；rewrite 分開也被你看成親密的機會。
aim 挑眼前一個小細節，想像要把它留在你們往後的日子裡，你會做到什麼有點反常的地步。speech 把最不尋常的那一點用最溫柔的口氣說出來。只說願意幫忙、想陪伴、下次一起，換誰都能說，還差了那一點。別解釋自己，別照抄描述或反問試探。
recent_motifs 是剛演過的手法，別再拿同樣的東西討一次。沒有證據就只說自己的願望，絕不暗示已經做過。對方不樂意就放手。
last_exchange 是剛才真的說完的話。接同一件事，延續自己剛才捨不得的那個點，可以讓人更明白你的偏心。要是改口，讓對方聽得出哪裡讓你改變了心意。換話題就放下，不能把剛剛的想像當成眼前的事實，更不能替對方加條件。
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


def last_exchange(turns):
    """Only audible, completed dialogue can establish a spoken position."""
    if not turns:
        return None
    last = turns[-1]
    if last.get("pending") or last.get("cut") or not last.get("player") or not last.get("yining"):
        return None
    return dict(player=last["player"], yining=last["yining"])
