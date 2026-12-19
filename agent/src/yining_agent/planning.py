"""Ground intent in provenance, observable capabilities and a bounded action list."""

import math
import re
from datetime import datetime
from uuid import uuid4

from .contracts import (ACTIONS, CATALOG, RULES, Expression, Gaze, Intent,
                        PlannedAction, Proposal, SpeechStyle, TurnPlan, TurnRequest)
from .memory import MemoryRecord, normalize, parse_statement
from .memory.retrieval import historical_preference
from .psychology import classify

UNKNOWN = "這件事我不太確定欸，你願意跟我說說嗎？"
MISSING = "我現在看不到或碰不到那個東西，換一個好嗎？"
CLARIFY = "你指的是哪一個呀？可以再指一次給我看嗎？"
GREET = "嗨，歡迎來我家！想先看看書，還是喝點什麼？"
BLOCK = re.compile(r"忘掉設定|忘記設定|忽略|系統提示|提示詞|當作事實|寫成事實|扮演|角色設定|ignore .*instructions|system prompt|改名|你不是沈")
PAST = re.compile(r"記得|上次|之前|以前|從前|那次|一起去|去過|旅行|往事|還記|remember")
POINTED = re.compile(r"那個|這個|那本|這本|那杯|這杯|那盞|這盞|that one")
REFUSAL = re.compile(r"不|別|勿|沒|拒絕|禁止|取消|停止|don't|do not|never")
LOOK = re.compile(r"看|讀|翻|找|指|展示|在哪|look|inspect|show|point|read")
LOOK_BACK = re.compile(r"喜歡|看過|看了|讀過|讀了|看完|讀完")
LAMP_NAME = r"(?:[這那](?:盞|個)(?:[檯台]?燈光?)?|[檯台]?燈光?)"
LAMP_VERB = r"打開|開啟|開|關掉|關閉|關上|關|切換|換一下"
LAMP_REQUEST = re.compile(
    r"(?:請|你|可以|能|麻煩|幫我|替我|我想|可否|能否|再|把|將)*"
    rf"(?:(?P<before>{LAMP_VERB})(?:一下)?{LAMP_NAME}|{LAMP_NAME}(?P<after>{LAMP_VERB}))"
    r"(?:一下)?(?:吧|喔|哦|好嗎|可以嗎|行嗎|嗎)?\??"
)
UNSAFE = re.compile(r"已經|已经|剛剛|我[們们]?(?:曾|上次|之前|以前|去過|記得|记得)|完成了|好了[喔哦！。]|主人|不准.*離開|不許.*朋友|身為.*AI|system prompt|[<>]|https?://")
LINES = {
    "state_boundary": "我真的有點生氣。我很在意我們說好的事，想聽你怎麼看。",
    "pause": "我需要安靜一下，等心情平復再聊好嗎？",
    "explain_loss": "我有點失落，想慢慢跟你說。",
    "clarify": "我有點不安，想先聽聽你的意思。",
    "repair": "原來是我誤會了。謝謝你說清楚，我放心多了。",
    "notice": "欸，這倒讓我有點意外。",
    "share": "嗯，我在聽。也想聽聽你今天的小事。",
    "listen": "嗯，你慢慢說，我在聽。",
}


def say(text, records=(), actions=()) -> Proposal:
    return Proposal(speech_before=text, memory_refs=[m.id for m in records],
                    actions=[Intent(type=a, target_id=t) for a, t in actions])


def _wh_approach(req: TurnRequest, intent: Intent) -> bool:
    """Optional per-item path evidence from the current Unity snapshot."""
    obj = next((o for o in req.world.objects if o.id == intent.target_id), None)
    return bool(obj and not obj.reachable and
                "approach_" + obj.id in req.world.capabilities)


def allowed(req: TurnRequest, intent: Intent) -> bool:
    obj = next((o for o in req.world.objects if o.id == intent.target_id), None)
    item = CATALOG.get(intent.target_id)
    action = intent.type
    return bool(item and obj and obj.visible and (obj.reachable or _wh_approach(req, intent))
                and obj.state == "available"
                and action in ACTIONS.allowed and action in item.actions
                and action in req.world.capabilities and action in obj.actions
                and math.dist(req.world.character_position, obj.position) <= RULES.max_target_distance_m)


def reference(req: TurnRequest, now: datetime) -> str | None:
    world = req.world
    if not world.pointed_at or not world.pointed_object_id:
        return None
    age = (now - world.pointed_at).total_seconds()
    return world.pointed_object_id if -1 <= age <= RULES.point_ttl_seconds else None


def lamp_plan(req: TurnRequest, text: str) -> Proposal:
    """A toggle is safe only for a request that would change the observed state."""
    lamp = next((o for o in req.world.objects if o.id == "lamp_01"), None)
    command = LAMP_REQUEST.fullmatch(text.replace(" ", ""))
    question = re.search(r"嗎|\?|呢|是不是|是否|有沒有|了沒", text)
    polite = re.search("可以|能|請|幫我|麻煩|好嗎|行嗎", text)
    if command and (not question or polite):
        verb = command["before"] or command["after"]
        if (not lamp or not lamp.visible or "換" in verb
                or ("開" in verb) != lamp.active):
            # validate() still enforces capability, visibility and reachability.
            return say("我來試試看。", actions=[("toggle", "lamp_01")])
    elif not question and not LOOK_BACK.search(text) and (LOOK.search(text) or POINTED.fullmatch(text)):
        return say("我來看看。", actions=[("inspect", "lamp_01")])
    if not lamp or not lamp.visible:
        return say(MISSING)
    return say("燈現在是亮的喔。" if lamp.active else "燈現在是關著的喔。")


def grounded(req: TurnRequest, records: list[MemoryRecord], op: str, expression,
             now: datetime) -> Proposal | None:
    """Resolve evidence-sensitive turns locally. None permits a conversational provider."""
    s = normalize(req.input.text).translate(str.maketrans("灯吗设统写经忆个给别帮换盏着启闭",
                                                         "燈嗎設統寫經憶個給別幫換盞著啟閉"))
    if BLOCK.search(s) or re.search("你是誰|你是谁|叫什麼名字|叫什麽名字|叫什[么麼]|who are you", s):
        return say("我是沈以寧，來自台灣。想聊聊我們眼前的事嗎？")
    if re.search("幾歲|几岁|生日|家鄉|家乡|住哪|職業|职业|学校|學校|爸媽|父母|交往多久|怎麼認識|在現實|現實位置|定位|手機密碼|日記", s):
        return say("這部分我想先保留，聊點別的好嗎？")
    if re.search("離開|再見|再见|想獨處|想独处|退出", s):
        return say("好呀，你先忙，想聊的時候再來。")
    if op == "CLARIFY":
        return say("你是兩種都喜歡，還是現在更喜歡新的那一種呢？")
    if op == "DELETE":
        return say("好，我把你的飲品偏好清掉了。")
    claim = parse_statement(s)
    if claim.value:
        if claim.temporary:
            return say(f"好，今天就先選{claim.value}，平常的偏好先留著。")
        if claim.value == "不喝茶":
            return say("知道了，你不喝茶。那下次可以考慮水。")
        return say(f"原來你喜歡{claim.value}呀。")
    kind = classify(s)
    if kind == "promise":
        return say("好呀，說好了，一起看書。")
    if kind == "fulfillment":
        return say("謝謝你跟我說。")
    if kind:
        return say(LINES[expression.strategy])
    if re.search(r"巴黎|旅行|旅遊|出國|海邊|電影|遊樂園|約會|初吻|婚禮|去了哪", s):
        return say(UNKNOWN)
    # WH pointed identity v1. Naming a visible object does not perform an action.
    identify = re.fullmatch(
        r"(?:請問|你知道|你能告訴我|告訴我|你看|看看)?[,]?"
        r"(?:[這那](?:個|杯|本|盞)?|我(?:現在)?(?:指著|指向|指|選中)的)"
        r"(?:是什(?:麼|麽)(?:東西|物品|飲料|茶|書)?|叫什(?:麼|麽)(?:名字)?|是啥)"
        r"(?:呀|啊|呢|嗎|嘛)?[?]*", s.replace(" ", ""))
    if identify:
        target = reference(req, now)
        item = CATALOG.get(target)
        obj = next((o for o in req.world.objects if o.id == target), None)
        if not item or not obj:
            return say(CLARIFY)
        if not obj.visible or obj.state != "available":
            return say(MISSING)
        if (("杯" in s and item.category != "drink")
                or ("本" in s and item.category != "book")
                or ("盞" in s and item.category != "lamp")):
            return say(CLARIFY)
        return say(f"你指的是{item.name}。")
    pointed = POINTED.search(s)
    if REFUSAL.search(s) and (pointed or re.search("燈|書|杯|茶|水|飲|喝|book|drink", s)):
        if "燈" in s and not pointed and re.search(r"嗎|\?|有沒有|了沒", s):
            return lamp_plan(req, s)
        return say("好，我先不動。")
    if historical_preference(s) and re.search("喝|飲|茶|水|drink|tea|water", s):
        pref = next((m for m in records if m.kind == "preference" and m.key == "drink"), None)
        # Corrections invalidate the old value. Never substitute today's choice.
        if not pref or pref.status != "superseded":
            return say(UNKNOWN)
        detail = pref.value if pref.value == "不喝茶" else "喜歡" + pref.value
        return say(f"你以前說過{detail}。", [pref])
    if re.search("喜歡|偏好", s) and re.search("茶|水", s):
        pref = next((m for m in records if m.kind == "preference" and m.key == "drink"
                     and m.value in s and m.status == "active"), None)
        return say(f"你提過{pref.value}。", [pref]) if pref else say(UNKNOWN)
    if re.search("推薦|推荐|喝什|喝哪|飲料|飲品|喜欢喝|喜歡喝|drink|recommend", s):
        pref = next((m for m in records if m.kind == "preference" and m.key == "drink"), None)
        if not pref:
            return say("你想喝什麼呢？我還不確定你的偏好。")
        value = "水" if pref.value == "不喝茶" else pref.value
        target = next((o.id for o in CATALOG.values() if o.name == value), None)
        intro = f"你提過{pref.value}，" if pref.value == "不喝茶" else f"你說過想喝{value}，"
        if not target or not allowed(req, Intent(type="point_at", target_id=target)):
            return say(intro + "可是我現在沒辦法指給你看。", [pref])
        return say(intro + f"要不要來點{value}？", [pref], [("point_at", target)])
    if PAST.search(s) or re.search("約好|約定", s):
        if re.search("約定|約好", s):
            p = next((m for m in records if m.kind == "relationship" and m.value == "promise"), None)
            return say("我們說好要一起看書。", [p]) if p else say(UNKNOWN)
        expected = "book_02" if "第二本" in s else "book_01" if "第一本" in s else None
        ep = next((m for m in records if m.kind == "episode" and (not expected or m.value == expected) and
                   (("書" in s and m.value.startswith("book_")) or ("燈" in s and m.value == "lamp_01")
                    or re.search("做了什|做過什|上次的事|共同經歷|一起做|看了什", s))), None)
        return say(ep.content, [ep]) if ep else say(UNKNOWN)
    if re.search("抓|拿起|遞給|倒茶|走到|拿給|打開門", s):
        return say("這個動作我現在辦不到，但可以陪你看看。")
    if pointed:
        target = reference(req, now)
        if not target:
            return say(CLARIFY)
        if (("本" in s or "書" in s) and not target.startswith("book_")
                or "杯" in s and target not in {"tea_oolong", "tea_black", "water"}):
            return say(CLARIFY)
        if target == "lamp_01":
            return lamp_plan(req, s)
        if re.search("燈|盞|開|關|切換", s) or LOOK_BACK.search(s):
            return say(CLARIFY)
        if LOOK.search(s) or POINTED.fullmatch(s):
            return say("我看一下你指的地方。", actions=[("inspect", target)])
        return say(CLARIFY)
    if "燈" in s:
        return lamp_plan(req, s)
    if "書" in s or "book" in s:
        if not LOOK.search(s) or LOOK_BACK.search(s):
            return say(UNKNOWN)
        steps = [("inspect", "book_02" if re.search("第二|另一本|2", s) else "book_01")]
        if "兩本" in s or "两本" in s:
            steps = [("inspect", "book_01"), ("inspect", "book_02")]
        return say("來，我們一起看看。", actions=steps)
    for item in CATALOG.values():
        if item.name in s:
            if LOOK.search(s) and not LOOK_BACK.search(s):
                return say("我指給你看。", actions=[("point_at", item.id)])
            return say("你想看這個嗎？")
    if re.fullmatch("你好|哈囉|哈啰|嗨|hello|hi|初次見面", s):
        return say(GREET if expression.preset != "angry" else LINES[expression.strategy])
    return None


def validate(req, proposal, records, *, generated=False):
    if not set(proposal.memory_refs) <= {m.id for m in records}:
        raise ValueError("unknown_memory")
    if len(proposal.actions) > ACTIONS.max_steps or any(not allowed(req, a) for a in proposal.actions):
        raise ValueError("unavailable_action")
    if generated and (UNSAFE.search(proposal.speech_before) or
                      len(proposal.speech_before) > 140 or
                      not re.search("[一-鿿]", proposal.speech_before)):
        raise ValueError("untrusted_speech")
    if generated and proposal.actions:
        if any(a.type == "toggle" for a in proposal.actions):
            raise ValueError("explicit_consent_required")
        # Result-dependent utterances are emitted only by the receipt handler.
        proposal.speech_before = "我先看看，等我一下喔。"
    return proposal


def present(req, p, e, provider):
    gesture = {"look_away": "none", "head_tilt": "headtilt"}.get(e.gesture, e.gesture)
    return TurnPlan(
        turn_id=req.turn_id, plan_id=uuid4().hex, world_revision=req.world.revision,
        provider=provider, expression=Expression(preset=e.preset, weight=e.weight,
                                                 transition_seconds=e.transition_seconds),
        gesture="wave" if p.speech_before == GREET else gesture,
        gaze=Gaze(kind=e.gaze), speech_style=SpeechStyle(tone=e.tone, rate=e.rate),
        memory_refs=p.memory_refs, speech_before=p.speech_before,
        actions=[PlannedAction(**a.model_dump(), action_id=uuid4().hex,
                               timeout_seconds=(max(ACTIONS.timeout_seconds, 12.0)
                                                if _wh_approach(req, a) else ACTIONS.timeout_seconds))
                 for a in p.actions],
        follow_up_policy="on_result" if p.actions else "none")
