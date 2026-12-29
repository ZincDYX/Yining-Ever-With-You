"""Evidence boundaries and stable property names. These checks never invent a fact."""
import re

from .statements import normalize


OWNER_READING = """
先找持有人，再區分物件與物件的屬性。物件的特徵歸於持有人。若同一人有多件同類物品，保留區別，無法區分時不要合併。
玩家本人一律摘「我」。親友使用原句中連續、能識別的完整稱謂，所有格一起保留；不可把相隔的字拼在一起。引用資料的主體與回話者無關。
"""

# Only readers of proposed facts have attribute/value fields and revision evidence.
OWNER_SCOPE = OWNER_READING + """
若資料屬於某人的物件，主人欄只填那個人，物件類別及要描述的特徵放在屬性欄。
更新同一物件的屬性只保留新值，原值或改變這件事本身不能充當新值。引用必須落在有新值的分句，省略主詞另標先行詞。
"""


# In 我室友, 我 is a possessive, not the subject of the following predicate.
# Veto only. Which claim to propose is always a model decision.
_POSSESSIVE = re.compile(
    r"我(?:的)?(?:室友|舍友|朋友|同[事學学桌屋]|同伴|家人|鄰居|邻居|學[長姊弟妹姐]|学[长姐弟妹]|"
    r"表[兄弟姊妹姐哥]|堂[兄弟姊妹姐哥]|[男女]友|[男女]朋友|老師|老师|隊友|队友|"
    r"哥哥?|姐姐?|姊姊?|弟弟?|妹妹?|爸爸?|媽媽?|妈妈?|[大二三小][哥姐弟妹])"
)


def possessive(line):
    return bool(_POSSESSIVE.search(line))


def possessive_spans(text):
    """Direct possessives, retaining the speaker's spelling and point of view."""
    first_person = text.translate(str.maketrans("你妳", "我我"))
    return tuple(text[m.start():m.end()] for m in _POSSESSIVE.finditer(first_person))


def bound_to(owner, clause):
    """Return the literal subject span or None. Never use an isolated substring twice."""
    if not owner.isalnum():
        return None
    if clause.count(owner) != 1:
        # A leading subject can own the object of the same predicate.
        # A second independent "我", a relative, or a quoted speaker cannot.
        if not (owner == "我" and clause.startswith("我") and clause.count("我") == 2
                and re.match(r"^我[給给把替將将拿用]我的", clause) and not possessive(clause)
                and not re.search(r"[說说他她你妳，,。]", clause)):
            return None
    start = clause.index(owner)
    end = start + len(owner)
    if owner == "我" and (possessive(clause) or re.match(r"(?:跟|和|與|与).{1,12}(?:都|一起)", clause[end:])):
        return None
    if owner != "我" and (owner in ("你", "妳", "他", "她", "別人", "對方", "我們", "我们")
                          or re.match(r"(?:說|说|覺得|觉得|以為|以为)我", clause[end:])):
        return None
    return start, end


def property_key(key):
    """Only fold unambiguous schema aliases, never fuzzy-merge people's names."""
    if not key.startswith("topic_"):
        return key
    label = normalize(key[6:])
    if label in {"稱呼", "称呼", "暱稱", "昵称", "暱称", "暱稱設定", "綽號", "绰号"}:
        return "topic_稱呼"
    return key
