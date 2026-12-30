"""Preserve the speaker on each channel without changing anyone's quotation."""
from . import life_history
from .contracts import CATALOG
from .memory.facts import report_of
from .memory.ledger import identity
from .memory.proofs import source_units


def owner_name(subject):
    if subject == "我":
        return "玩家本人"
    if subject.startswith("我家"):
        return "玩家" + subject[1:]
    return "玩家的" + identity(subject) if subject.startswith("我") else subject


def views(evidence):
    """Make assistant-facing records referential. Raw player text stays attributed."""
    from .resolution import EvidenceScope

    result = {}
    for ref, data in evidence.items():
        item = dict(data)
        item.pop("owner", None)
        if "subject" in item:
            if item.get("proposal"):
                item["basis"] = "玩家當時發出的邀請原話。只證明提議，不證明答應、承諾、已完成或當下授權。"
            if item.get("experience"):
                item["basis"] = "玩家陳述的生活事件。source 只是玩家原話的一個片段，day 是告知日。不代表以寧在場，不能從缺漏斷言玩家沒說過某個細節。"
            if "value" in item and "action" not in item:
                item["basis"] = "自述屬性，只證明值，不證明展示、目擊或交付"
                if "valid_for" in item:
                    item["時效"] = ("臨時選擇" if item.get("temporary") else
                                        "長期有效" if "usual" in item["valid_for"] else "以前的版本")
            item["subject"] = owner_name(item["subject"])
        if item.get("action") and item.get("target") in CATALOG:
            item["observed_target"] = CATALOG[item["target"]].name
            # Old saves also contain a generic "we saw it" summary. Resolve
            # the performer from the structured receipt, never that caption.
            if item.get("actor") == "yining":
                item["actor"] = "以寧"
                item["basis"] = "以寧執行。shared 只證明玩家也在場，不能說是玩家做的。"
            else:
                item["basis"] = "場景成功回執，只有 shared 為真才是共同經歷"
        if item.get("player_action") and item.get("actor") == "player":
            item["actor"] = "玩家"
        if "event" in item:
            item["actor"] = "玩家"
            item["玩家原話"] = item.pop("source", "")
            # Recompute from this view, never copy a previously expanded edge.
            item.pop("linked_origin", None)
            parent = EvidenceScope.origin(evidence, ref)
            if parent:
                item["linked_origin"] = {"ref": parent, "玩家原話": evidence[parent]["source"]}
        result[ref] = item
    return result


def speaker_frame(evidence):
    """Index the subjects of *projected* records, not the pronouns in their text.

    An event preserves its speaker, a fact its subject, and a receipt its
    performer. A shared receipt does not make both witnesses performers.
    """
    frame = {"input": "player", "reply": "yining", "state": "yining", "trust": "yining>player"}
    for ref, row in evidence.items():
        if row.get("event") or row.get("player_action") or row.get("action"):
            actor = row.get("actor")
            if actor in ("玩家", "player"):
                frame[ref] = "player"
            elif actor in ("以寧", "yining"):
                frame[ref] = "yining"
            # Legacy receipts with no performer prove no personal attribution.
        elif row.get("subject"):
            frame[ref] = "player" if row["subject"] == "玩家本人" else "other"
    return frame


def last_delivery(recent):
    """Describe only the last row of WorkingSet.view, never a proposed reply.

    A receipt confirms a prefix in Unicode code points, not the listener's
    attention or the reason for stopping. The prefix itself stays in dialogue.
    A silent turn has no delivery status and cannot inherit an older one.
    """
    if not recent:
        return None
    last = recent[-1]
    if last.get("pending"):
        return dict(status="pending", characters=0)
    said = last.get("yining") or ""
    if last.get("cut"):
        return dict(status="interrupted", characters=len(said))
    if said and last.get("cut") is False:
        return dict(status="delivered", characters=len(said))
    return None


def dialogue(turns):
    result = []
    for t in turns:
        for speaker, key in (("玩家", "player"), ("以寧", "yining")):
            if t.get(key) and not (key == "yining" and t.get("pending")):
                result.append([speaker, t[key]])
        if t.get("outcomes"):
            result.append(["場景回執", t["outcomes"]])
    return result


def contact(scene):
    """An immediate transfer or a witnessed look at an observation-only detail."""
    return bool(scene.get("handoff") or scene.get("source") in ("point", "gaze") and any(
        o["id"] == scene.get("pointing") and o.get("background") for o in scene.get("objects", ())))


def focus_recall(correction, required):
    """Keep the evidence window and immediate pronoun context, not distracting props.

    The actor cannot see invented examples, speculative goals or room details
    when repairing a supported answer. The reviewer still judges the quote.
    """
    selected = correction["evidence"]
    correction.update(continuity={}, earlier=[], delivery=[], avoid_phrasing=[])
    if required and all(selected.get(h, {}).get("event") for h in required):
        # A response and the event it refers to may both be needed. Only a
        # verified edge within this view can resolve words in a later quote.
        from .resolution import EvidenceScope

        origins = {EvidenceScope.origin(selected, h) for h in required} - {None}
        keys = set(required) | origins
        correction.update(
            evidence={k: v for k, v in selected.items() if k in keys},
            scene=dict(source=correction["scene"]["source"], senses={}, objects=[]),
            objective=dict(chosen=sorted(required), period=correction["objective"]["period"]),
            revision="按原話說明具體事情。若問起後續回應的原因，用 linked_origin 的玩家原話說清原事件，"
                     "不要僅複述代詞。原事件和後續回應若都用到，分別引用兩筆。"
                     "如果還問現在的感覺，另起一句以自己為主語直接說出當下感受，不反問。"
                     "不要揣測動機、推測已經和好或補充其他經歷。引用每一筆用到的記錄。")
    elif required and all(selected.get(h, {}).get("action") and selected[h].get("shared") for h in required):
        correction.update(evidence={k: row for k, row in selected.items() if k in required},
                          scene=dict(source=correction["scene"]["source"], senses={}, objects=[]),
                          revision="按共同操作的真實回執，使用 observed_target 回答物件名，引用該回執。只說確認的事，不補充故事或聲稱重新執行。")
    elif required and all(selected.get(h, {}).get("value") for h in required):
        # Both analyses independently chose these typed values. Bind exactly
        # that subset; do not allow the actor to switch owner or period.
        correction["evidence"] = {k: row for k, row in selected.items() if k in required}
        correction["objective"] = dict(period=correction["objective"]["period"],
                                       chosen=sorted(required))
        correction["scene"] = dict(source=correction["scene"]["source"], senses={}, objects=[])
        correction["revision"] = (
            "只回答問題中所問的屬性。每個人在一句短口語中說清楚對應的 value，保留原值，"
            "只引用 chosen。由遊戲另行處理動作，不說自己指了、看到、拿過或正在操作，"
            "只在問題涉及時間或版本時標明對應時段，不補地點或額外情節。無從判斷才澄清，不猜測。")


def limit_partial_recall(correction):
    """Do not pressure a revision into claiming knowledge of missing details."""
    correction["revision"] = (
        "上一輪核對只找到相關主題，沒確認所問細節。每筆資料是節錄，無法證明玩家當時說了哪些別的話。"
        "只談自己此刻記得多少，對無法確定的部分坦白沒把握。不猜、不判斷玩家有沒有告訴過你。"
        "若只說自己沒把握用 refs=[]，若也提到確實記得的部分，只引用有明確原文支持的資料。")


def focus_disclosure(correction, recent):
    """Keep the relationship and the utterance, not unrelated room lore."""
    correction.update(
        scene=dict(source=correction["scene"]["source"], senses={}, objects=[]),
        earlier=[], delivery=[], evidence={}, recent=recent[-1:],
        revision="對方在告訴你一件事，不是在考記憶。接住這句話，只說你現在聽到後的直接感受，"
                 "照顧當下的關係狀態。不要推測目的、代對方作主、提之前發生的事或暗示已經和好。"
                 "不說動作，不作承諾，不用反問句。口語短句，refs=[]。")


def social_context(base):
    """A second attempt at conversation must not import new assertions.

    Use a positive list. Removing only evidence leaves a second copy of
    authored lore in the actor card and repair objective.
    """
    return dict(
        player=base["player"], player_profile=base.get("player_profile", {}),
        previous=base["previous"], avoid_phrasing=[],
        character={k: v for k, v in base["character"].items() if k in ("voice", "address")},
        state=base["state"], decision={"emotion": base["decision"]["emotion"]},
        scene=dict(source=base["scene"]["source"], senses={}, objects=[]),
        evidence={}, recent=[], earlier=[], continuity={}, delivery=[],
        objective=dict(present_only=True),
        revision="接住對方此刻的心情。只表達你現在的感受或意願，不把對方的猜想說成自己的習慣或經歷。")


def response_context(base, read, decision, source=None):
    """Limit a fresh performance about a disclosure to verified current facts.

    A reappraisal may discard a draft. Recreating it from the original scene
    would once again expose unrelated backstory and superseded values.
    """
    if (not decision.action and not read.recall and not read.select and read.action == "none"
            and source and source.question == "other" and not source.premise and source.questions
            and all(kind == "feeling" for kind, _ in source.questions)
            and source.presentation != "show" and not decision.links and not decision.parent
            and not decision.accepted and base["scene"]["source"] in ("text", "asr")
            and not contact(base["scene"])):
        # Acknowledging a feeling can coincide with an affectionate act.
        # Supply its confirmed meaning but no biography or room backstory.
        current = social_context(base)
        current["objective"]["questions"] = source.questions
        current["decision"]["event"] = decision.event or "none"
        return current
    if (decision.action or read.recall or base.get("questions")
            or read.action != "none" or read.who not in ("self", "other")
            or read.select or base["scene"]["source"] not in ("asr", "text")):
        return base
    event = decision.event and read.who == "self" and read.event == decision.event
    if (source and source.question == "other" and not source.questions and not source.disclosures
            and source.presentation != "show" and not source.premise and not decision.event
            and not decision.accepted and not decision.parent and not decision.links
            and not read.facts and read.event == "none" and not base["scene"].get("pointing")):
        return social_context(base)
    if not event and (decision.event or read.event != "none" or not decision.accepted):
        return base
    facts = [report_of(owner_name(f.subject), f.literal, f.excerpt, f.proposal) if f.excerpt else
             dict(subject=owner_name(f.subject), attribute=f.attribute, value=f.literal,
                  operation=f.operation) for f in decision.accepted]
    voice = {k: v for k, v in base["character"].items() if k in ("voice", "address")}
    context = dict(base, character=voice, current_facts=facts, scene=dict(
        source=base["scene"]["source"], senses={}, objects=[]),
        earlier=[], recent=[], continuity={}, evidence={}, delivery=[], avoid_phrasing=[])
    if event:
        # A relationship disclosure can have an addressee without being a
        # question about their life. Do not reintroduce a previous premise.
        context.update(objective=dict(event=decision.event),
                       revision="只回應玩家剛說的這件事。用一句短話說此刻自己的感受。不要補述背景、"
                                "過往、持續時間或對方的動機，不代替對方說話，不承諾已原諒。refs=[]。")
    return context


def focus_setting(correction, question):
    """Regenerate from authored material, without importing stored player experiences."""
    if question == "biography":
        correction["scene"] = dict(source=correction["scene"]["source"], senses={}, objects=[])
    correction.update(evidence={}, earlier=[], recent=[], continuity={}, delivery=[], avoid_phrasing=[],
                      objective=dict(question=question),
                      revision="先逐項從 character.life、identity、物品來源核對提問中的前提與答案。"
                               "有答案的部分只說最相關的短句，保留原文關鍵詞。每個事實只選一個最直接的來源。"
                               "沒有來源的部分只表明不確定，切勿承認或否認那段過去，別重複問題前提。"
                               "不增加動機、感想或細節，不反問。refs=[]，不屬於存檔記憶。")


def limit_recall(correction, *, hide_premise=False):
    """A room full of candidates is not evidence of the player's past."""
    correction.update(
        scene={"source": correction["scene"]["source"], "senses": {}, "objects": []},
        continuity={}, earlier=[], recent=[], delivery=[], avoid_phrasing=[],
        objective={"answerable": False},
        revision="目前無法確認問題的前提或答案。只用一句戀人之間自然的短句說自己沒把握。"
                 "別重述問題，別補充情節、答案、候選、否認或理由，別反問。refs=[]，只說話。"
    )
    if hide_premise:
        # Keep the original utterance for the critic. A rejected background
        # detail must not seed its own reconstruction by the actor.
        correction["objective"]["hide_premise"] = True


def actor(packet):
    """Only this view can generate utterances. Do not put instructions into history."""
    current = packet["player"]
    if packet.get("objective", {}).get("hide_premise"):
        # The player's profile, the current goal and the original question may
        # all repeat unverified context. Build from an allowlist, not a copy.
        return {"玩家詢問一段無法確認的經歷": True, "evidence": {},
                "objective": {"answerable": False}, "revision": packet["revision"]}
    room = dict(packet["scene"])
    if not room["senses"].get("room"):
        room.pop("layout", None)
    if room["senses"].get("focus") != "comic" and not room["senses"].get("page"):
        room.pop("comic", None)
    author = packet["character"]
    result = dict(character=life_history.character(author),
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
    if result["evidence"] and packet.get("objective", {}).get("answerable") is not False:
        result["frame"] = speaker_frame(result["evidence"])
    if "decision" in packet:
        result["confirmed_decision"] = packet["decision"]
    if packet.get("current_facts"):
        result["current_facts"] = packet["current_facts"]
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
    # The reviewer estimates new third-party exposure independently. Mask
    # the score both in the streaming vector and in the validated named form.
    appraisal = candidate.get("appraisal")
    if isinstance(appraisal, dict):
        candidate = dict(candidate, appraisal={k: v for k, v in appraisal.items() if k != "threat"})
    elif isinstance(appraisal, list) and len(appraisal) == 8:
        candidate = dict(candidate, appraisal=[*appraisal[:6], None, appraisal[7]])
    return dict(player=packet["player"], source=packet["source"], senses=packet["senses"],
                pointing=packet["pointing"], objects=packet["objects"],
                evidence=views(packet["evidence"]), state=packet["state"],
                prior_outcomes=[r for turn in packet.get("recent", ()) for r in turn.get("outcomes", ())],
                opportunities=packet["continuity"]["opportunities"],
                candidate=candidate, source_units=source_units(packet["player"]) if candidate.get("facts") else {})


def current_disclosure(scope):
    return bool(scope and scope.disclosures and not scope.questions and not scope.premise
                and scope.question == "other" and scope.presentation != "show")


def review_sources(view, scope):
    """Separate recall from biography before the judge chooses sources.

    In a pure recall or current-feeling question, an item's backstory can
    neither prove a shared action nor support a new autobiographical claim.
    Preserve names and live affordances, remove fiction as a citation source.
    """
    fresh = (current_disclosure(scope) and not view["以寧草稿"].get("refs")
             and not view["scene"].get("pointing") and not view["scene"].get("handoff"))
    if not fresh and (not scope or scope.question != "other" or not scope.questions
            or scope.presentation == "show" or scope.disclosures
            or any(kind not in ("memory", "feeling") for kind, _ in scope.questions)):
        return view
    room = dict(view["scene"])
    room["objects"] = [{k: v for k, v in obj.items() if k not in ("canon", "background", "keepsake")}
                       for obj in room["objects"]]
    character = {k: v for k, v in view["character"].items() if k in ("voice", "limits")}
    return dict(view, scene=room, character=dict(character, life={}, life_keys=[]))


def speech_review(base, line):
    """The critic identifies required evidence before seeing any reader votes."""
    card = base["character"]
    scene = base["scene"]
    fields = ("day", "source", "senses", "pointing", "objects", "told", "comic", "handoff")
    return dict(player_profile=base.get("player_profile", {}), character=life_history.character(card, critic=True),
                scene={k: scene[k] for k in fields if k in scene},
                # WorkingSet already bounds this to 12 turns / 2700 units.
                # Keep the same role-labelled dialogue the performer saw.
                dialogue=dialogue(base["recent"]), evidence=views(base["evidence"]),
                state=base.get("state", {}), current_facts=base.get("current_facts", []),
                玩家原話=base["player"], 以寧草稿=line)
