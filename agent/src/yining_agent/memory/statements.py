"""Small deterministic grammar. Unmatched text remains conversation, never evidence."""

import re
import unicodedata

from .models import POLICY, MemoryPolicy, Statement

_CHARS = str.maketrans({
    "欢": "歡", "乌": "烏", "龙": "龍", "红": "紅", "绿": "綠", "说": "說",
    "错": "錯", "实": "實", "爱": "愛", "开": "開", "矿": "礦", "乐": "樂",
    "现": "現", "书": "書", "听": "聽", "诗": "詩", "画": "畫", "请": "請",
    "饮": "飲", "记": "記", "过": "過", "们": "們", "约": "約", "违": "違",
    "认": "認", "误": "誤", "会": "會", "没": "沒", "戏": "戲", "游": "遊",
    "里": "裡", "这": "這", "为": "為", "关": "關", "担": "擔", "应": "應",
    "诺": "諾", "确": "確", "对": "對", "还": "還", "让": "讓", "个": "個",
    "随": "隨", "尔": "爾", "较": "較", "时": "時", "从": "從", "变": "變",
    "读": "讀", "刚": "剛", "历": "歷", "经": "經", "么": "麼", "发": "發",
})


def normalize(text: str) -> str:
    """Normalize script variants used by the grammar, preserving negation/questions."""
    s = unicodedata.normalize("NFKC", text).strip().lower().translate(_CHARS)
    return re.sub(r"\s+", " ", s).rstrip("。.!！ ")


def canonical_value(text: str, policy: MemoryPolicy = POLICY) -> tuple[str, str]:
    """Resolve only allowlisted values. Untrusted editor text cannot become a prompt."""
    raw = normalize(text)
    value = policy.aliases.get(raw, raw)
    for key, values in policy.values.items():
        if value in values:
            return key, value
    raise ValueError("unknown_preference")


def parse_statement(text: str, policy: MemoryPolicy = POLICY) -> Statement:
    """Return a candidate, e.g. parse_statement('我也喜歡紅茶').operation == 'MERGE'."""
    s = normalize(text)
    if re.fullmatch(r"(?:請)?忘(?:掉|記)(?:我的?|我說過的)(?:飲料|飲品|喝的)偏好", s):
        return Statement(operation="DELETE", key="drink")
    correction = re.fullmatch(
        r"(?:我)?(?:之前|以前|剛才|上次)?(?:我)?(?:說錯了?|記錯了?)[,、 ]*(?:其實)?(.+)", s
    )
    if correction:
        s = correction.group(1)
    if re.fullmatch(r"(?:其實)?我?(?:一直|從來)?(?:都)?不喝茶", s):
        return Statement(operation="CORRECT" if correction else "UPDATE",
                         key="drink", value="不喝茶")
    match = re.fullmatch(
        r"(?:其實)?(今天|現在|以前)?(我)?(今天|現在)?(也|更|最|比較|改成)?"
        r"(喜歡|想|偏好|愛)(喝|聽|看|讀)?(.+?)(?:喔|哦|啦)?", s
    )
    english = re.fullmatch(r"i (also |now )?(like|prefer) (.+)", s)
    if english:
        marker, verb, raw = english.groups()
        modifier = "也" if marker == "also " else "更" if verb == "prefer" or marker else ""
        temporary = False
        activity = None
    elif match:
        before, subject, after, modifier, verb, activity, raw = match.groups()
        if before == "以前" or (not subject and not correction and not modifier and not before):
            return Statement()
        temporary = "今天" in (before, after) or verb == "想"
    else:
        return Statement()
    try:
        key, value = canonical_value(raw, policy)
    except ValueError:
        return Statement()
    if value == "不喝茶" or (activity and activity not in {
        "drink": "喝", "book": "看讀", "music": "聽"
    }.get(key, "")):
        return Statement()
    if correction and temporary:
        return Statement(operation="CLARIFY", key=key, value=value)
    op = "ADD"
    if correction:
        op = "CORRECT"
    elif modifier == "也":
        op = "MERGE"
    elif modifier or temporary:
        op = "UPDATE" if not temporary else "ADD"
    return Statement(operation=op, key=key, value=value, temporary=temporary)
