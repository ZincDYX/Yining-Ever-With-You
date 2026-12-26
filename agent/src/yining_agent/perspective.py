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
            if "value" in item and "action" not in item:
                item["basis"] = "自述屬性，只證明值，不證明展示、目擊或交付"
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


def contact(scene):
    """An immediate transfer or a witnessed look at an observation-only detail."""
    return bool(scene.get("handoff") or scene.get("source") in ("point", "gaze") and any(
        o["id"] == scene.get("pointing") and o.get("background") for o in scene.get("objects", ())))


def limit_recall(correction):
    """A room full of candidates is not evidence of the player's past."""
    correction.update(
        scene={"source": correction["scene"]["source"], "senses": {}, "objects": []},
        continuity={}, earlier=[], recent=[], delivery=[], avoid_phrasing=[],
        objective={"answerable": False},
        revision="目前無法確認問題的前提或答案。只用一句戀人之間自然的短句說自己沒把握。"
                 "別重述問題，別補充情節、答案、候選、否認或理由，別反問。refs=[]，只說話。"
    )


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
    if packet.get("objective", {}).get("answerable") is False:
        result["character"] = {}
    if contact(room):
        # Keep relationship evidence and current state. Unrelated player facts are
        # especially prone to being attributed to the object receiving attention.
        target = room.get("handoff", {}).get("item") or room.get("pointing")
        room["objects"] = [o for o in room["objects"] if o["id"] == target]
        result.update(dialogue=[], earlier_player_quotes=[], continuity={},
                      evidence={k: v for k, v in result["evidence"].items() if v.get("event")})
    if packet.get("player_profile"):
        result["player_profile"] = packet["player_profile"]
    if packet.get("delivery"):
        result["recent_delivery"] = packet["delivery"]
    if "objective" in packet:
        result["revision"] = packet["revision"]
        result["objective"] = packet["objective"]
    if current:
        result["玩家剛說"] = current
    else:
        result["玩家未說話"] = True
    return result


INPUT_FIELDS = frozenset({"facts", "appraisal", "feeling", "reliability", "action", "target", "page", "plan"})
SPEECH_FIELDS = frozenset({"speech", "refs", "move"})


def input_review(packet, candidate):
    """Blind the second event reading to the first label, link, prose and reply."""
    return dict(player=packet["player"], source=packet["source"], senses=packet["senses"],
                pointing=packet["pointing"], objects=packet["objects"],
                evidence=views(packet["evidence"]), state=packet["state"],
                opportunities=packet["continuity"]["opportunities"],
                candidate=candidate)


def speech_review(base, line):
    """The critic identifies required evidence before seeing any reader votes."""
    card = base["character"]
    scene = base["scene"]
    fields = ("day", "source", "senses", "pointing", "objects", "told", "comic", "handoff")
    return dict(player_profile=base.get("player_profile", {}), character={k: card[k] for k in ("identity", "voice", "limits", "bio", "interests")},
                scene={k: scene[k] for k in fields if k in scene},
                dialogue=dialogue(base["recent"][-2:]), evidence=views(base["evidence"]),
                玩家原話=base["player"], 以寧草稿=line)
