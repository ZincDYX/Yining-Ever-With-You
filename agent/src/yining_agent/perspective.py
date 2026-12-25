"""Preserve the speaker on each channel without changing anyone's quotation."""
from .memory.ledger import identity


def owner_name(subject):
    if subject == "我":
        return "玩家本人"
    if subject.startswith("我家"):
        return "玩家" + subject[1:]
    return "玩家的" + identity(subject) if subject.startswith("我") else subject


def views(evidence):
    """Make assistant-facing records referential. Raw player text stays attributed."""
    result = {}
    for ref, data in evidence.items():
        item = dict(data)
        item.pop("owner", None)
        if "subject" in item:
            item["subject"] = owner_name(item["subject"])
        if "event" in item:
            item["actor"] = "玩家"
            item["玩家原話"] = item.pop("source", "")
        result[ref] = item
    return result


def dialogue(turns):
    result = []
    for t in turns:
        for speaker, key in (("玩家", "player"), ("以寧", "yining")):
            if t.get(key):
                result.append([speaker, t[key]])
    return result


def actor(packet):
    """Only this view can generate utterances. Do not put instructions into history."""
    current = packet["player"]
    room = dict(packet["scene"])
    if not room["senses"].get("room"):
        room.pop("layout", None)
    if room["senses"].get("focus") != "comic" and not room["senses"].get("page"):
        room.pop("comic", None)
    author = packet["character"]
    result = dict(character={k: v for k, v in author.items() if v and k not in ("past", "anchor")},
                  scene=room, state=packet["state"], continuity=packet["continuity"],
                  evidence=views(packet["evidence"]), avoid_phrasing=packet["avoid_phrasing"],
                  earlier_player_quotes=packet["earlier"], dialogue=dialogue(packet["recent"]))
    if "objective" in packet:
        result["revision"] = packet["revision"]
        result["objective"] = packet["objective"]
    if current:
        result["玩家剛說"] = current
    else:
        result["玩家未說話"] = True
    return result


def review(base, book, read, line, eligible):
    """Neither speaker is the reviewer. Keep judgment independent of stage directions."""
    card = base["character"]
    scene = base["scene"]
    fields = ("day", "source", "senses", "pointing", "objects", "told", "comic")
    return dict(roles={"玩家": "人類，原話第一人稱指玩家自己", "以寧": "女友，台詞第一人稱指以寧"},
                character={k: card[k] for k in ("identity", "voice", "limits", "bio", "interests")},
                scene={k: scene[k] for k in fields if k in scene},
                dialogue=dialogue(base["recent"][-3:]), evidence=views(book.evidence),
                intentions=base["continuity"]["opportunities"], eligible=list(eligible),
                玩家原話=base["player"], input=read.model_dump(), 以寧草稿=line.model_dump() if line else None)
