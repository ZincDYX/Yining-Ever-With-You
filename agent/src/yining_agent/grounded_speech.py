"""Keep recalled properties attached to the person and clause that support them."""
import re
from dataclasses import dataclass

from .memory.anchors import folded
from .memory.facts import family_role, owner_key


# Match a whole title before considering a pronoun. A single kinship character
# is only a title in its own right with an explicit possessor or at the start.
_TITLE = (r"[表堂][兄哥姐弟妹]|[大小长二三四五六七八九十][哥姐弟妹]|"
          r"哥哥|姐姐|弟弟|妹妹|爸爸|妈妈|室友|舍友|同学|同事|朋友|老师|邻居|队友|[男女]朋?友")
_REPORT = re.compile(r"我(?:还)?(?:记得|记着|印象中|印象里|没记错|知道|想想|觉得)|"
                     r"你(?:之前|曾经)?(?:告诉过?我|(?:跟我|对我)?(?:说过|提过))")
_CHOICE = re.compile(r"我(?:(?:会|想|就|更|比较|还是|打算|建议|来){0,3}(?:挑选?|选用?|推荐|建议)"
                     r"|(?:会|想|打算|建议|来){1,2}(?:配|搭|用|留|送|放))$")
_TOPIC = re.compile(r"(?:的|[这那]一?[边份件个段款杯张本首套]|的话|呢|嘛)?$")


def _owner(name):
    name = name.replace("姊", "姐")
    return family_role(name) or name


def _holders(evidence):
    names = {owner_key(row["subject"]).replace("姊", "姐") for row in evidence.values()
             if row and row.get("subject")}
    # Prefer the complete name over a role or a shorter name inside it.
    labels = [re.escape(n) for n in sorted(names, key=len, reverse=True) if len(n) > 1]
    labels.append(_TITLE)
    return re.compile(r"(?P<whose>[你我]的?)?(?P<name>" + "|".join(labels) +
                      r")|(?:^|(?P<short>[你我]的?))(?P<role>[爸妈哥姐弟妹])(?=$|的|是|也|喜欢|爱|最|常)|"
                      r"(?P<person>[你我])|(?P<other>^[他她])")


def _spoken_owner(match):
    """A first-person possessive in the reply belongs to the character."""
    if match["person"]:
        return "我" if match["person"] == "你" else "@speaker"
    if (match["whose"] or match["short"] or "").startswith("我"):
        return "@speaker"
    return "@other" if match["other"] else _owner(match["name"] or match["role"])


def _owners(holders, before, after):
    before = _REPORT.sub("", before.replace("妳", "你").replace("姊", "姐"))
    mentions = list(holders.finditer(before))
    if not mentions:
        # Inverted answers such as 八月是你妹妹的生日.
        if tail := re.match(r"(?:才?是|属于)(.+)", after.replace("妳", "你").replace("姊", "姐")):
            if holder := holders.match(tail[1]):
                yield _spoken_owner(holder)
        return
    last = mentions.pop()
    yield _spoken_owner(last)
    # Only an explicit joint subject can share one occurrence of the value.
    while mentions and before[mentions[-1].end():last.start()] in ("和", "与", "跟", "、"):
        last = mentions.pop()
        yield _spoken_owner(last)


def _counterpart(expected, holders, question):
    """Only defer a pronoun when the player named one unambiguous relative."""
    others = {owner for _, owner in expected} - {"我"}
    if not question or len(others) != 1 or not any(owner == "我" for _, owner in expected):
        return None
    name, = others
    if not family_role(name):
        return None
    mentions = list(holders.finditer(question))
    titles = [_owner(m["name"] or m["role"]) for m in mentions if m["name"] or m["role"]]
    if titles == [name] and any(m["person"] == "我" for m in mentions):
        return ("他" if name[0] in "爸哥弟" else "她"), name


def _recipient(holders, topic, before, after, counterpart):
    """Identify a candidate recipient separately from the speaker choosing for them."""
    choice = _CHOICE.search(before)
    if not choice:
        return None
    left = before[:choice.start()]
    right = re.match(r"(?:送给|留给|给|推荐给|更?适合)(.+)", after)
    previous = holders.match(topic)
    if right and (left or previous and _TOPIC.fullmatch(topic[previous.end():])):
        return None  # Two potential targets.
    phrase = right[1] if right else left or topic
    phrase = re.sub(r"^(?:给|帮|替|为|至于)", "", phrase.replace("妳", "你").replace("姊", "姐"))
    name = holders.match(phrase)
    if name and _TOPIC.fullmatch(phrase[name.end():]):
        if counterpart and name["other"] == counterpart[0]:
            return counterpart[1]
        return _spoken_owner(name)


def _covered(speech, expected, holders, values, *, counterpart=None, advice=False):
    """A single owner may be implicit. Multiple owners each require a local mention."""
    multiple = len({owner for _, owner in expected}) > 1
    found = set()
    unresolved = False
    parts = re.split(r"([，,。！？!?；;])", speech)
    for index in range(0, len(parts), 2):
        clause = parts[index]
        topic = parts[index - 2] if index and parts[index - 1] in ("，", ",") else ""
        start = 0
        for match in values.finditer(clause):
            before = clause[start:match.start()]
            recipient = (_recipient(holders, "" if start else topic, before, clause[match.end():], counterpart)
                         if advice else None)
            start = match.end()
            value = match.group()
            if recipient:
                # The local check may veto a contradiction, but only a vote
                # on the whole answer can confirm this syntactic reading.
                found.add((value, recipient))
                unresolved = True
                continue
            for owner in _owners(holders, before, clause[start:]):
                if owner == "@other" and not multiple and (value, "我") not in expected:
                    continue
                if (owner == "@other" and counterpart and before.startswith(counterpart[0])
                        and not before.startswith(counterpart[0] + "们")
                        and (value, counterpart[1]) in expected and (value, "我") not in expected):
                    # Leave it uncovered. Only an independent vote on every
                    # mention in speech order can resolve this pronoun.
                    unresolved = True
                    continue
                found.add((value, owner))
    if not found <= expected:
        raise ValueError("wrong_owner")
    return not unresolved and (not multiple or found == expected)


def _prefix(text, items, evidence, *, trim, defer, question):
    """Drop a trailing anecdote only after every selected value is present.

    No invented connectors or phrase substitution. The exact retained text
    still goes through the same independent coverage and safety review.
    """
    expected = {(folded(item["value"]), _owner(owner_key(item["subject"]))) for item in items}
    holders = _holders(evidence)
    literals = sorted({value for value, _ in expected}, key=len, reverse=True)
    values = re.compile("|".join(map(re.escape, literals)))
    stops = re.finditer(r"[。！？!?]+", text) if trim else ()
    for stop in stops:
        lead = text[:stop.end()]
        if any(char in lead for char in "「」『』“”‘’\"()（）"):
            continue
        words = folded(lead)
        if all(value in words for value in literals) and _covered(words, expected, holders, values):
            return lead, ()
    words = folded(text)
    counterpart = _counterpart(expected, holders, question) if defer else None
    contextual = bool(defer and question)
    covered = _covered(words, expected, holders, values, counterpart=counterpart, advice=contextual)
    # Even when only one person's value was elided, review the complete
    # alignment. Never infer the other recipient from the citation order.
    distinct = len(literals) == len(items) and len({owner for _, owner in expected}) > 1
    if covered and not (contextual and distinct):
        return text, ()
    # Explicit contradictions already failed in _covered. A missing grammatical
    # subject may be recoverable from the question, but only for distinct values.
    # Overlapping values, shared values and repeated occurrences remain ambiguous.
    found = values.findall(words)
    if (not defer or len(literals) != len(items) or len(found) != len(items)
            or set(found) != set(literals)):
        raise ValueError("wrong_owner")
    return text, tuple(found)


@dataclass(frozen=True)
class ContextValue:
    """A proposed split of one cited value, never an additional fact."""
    ref: str
    supplied: str
    spoken: str

    @property
    def reconstructed(self):
        return self.supplied + self.spoken


class LocationAnswer(ContextValue):
    """The player supplies the trailing activity in a where-question."""

    @property
    def reconstructed(self):
        return self.spoken + self.supplied


@dataclass(frozen=True)
class ParticleValue(ContextValue):
    """A single proposed 的 alternation, with no content borrowed from the question."""
    particle_at: int

    @property
    def reconstructed(self):
        left, right = self.spoken[:self.particle_at], self.spoken[self.particle_at:]
        return left + (right[1:] if right.startswith("的") else "的" + right)


def _unique_answer(ref, answer, speech, evidence, *, compact=False):
    if answer not in speech or speech.find(answer) != speech.rfind(answer):
        return False
    for key, other in evidence.items():
        if key != ref and other.get("attribute") and other.get("value"):
            literal = folded(other["value"])
            if compact:
                literal = literal.replace("的", "")
            if literal and (answer in literal or literal in answer):
                return False
    return True


def _particle_value(ref, item, speech, evidence):
    """Offer only a descriptive preference to the independent semantics check."""
    attribute = folded(item["attribute"])
    raw = item["value"]
    value = folded(raw)
    if (not re.search(r"喜欢|喜爱|偏好|偏爱|最爱|爱好", attribute)
            or re.search(r"名|称呼|地址|地点|位置|城市|景点|国家|作品|书目|曲目", attribute)
            or item.get("domain", "attribute") != "attribute"
            or not re.fullmatch(r"[一-鿿]+", value) or value.count("的") > 1
            or any(c.isnumeric() or c in "两半每年月日周时分秒" for c in value)
            or re.search(r"[《》「」『』“”]", speech)):
        return None
    compact = value.replace("的", "")
    if not _unique_answer(ref, compact, speech.replace("的", ""), evidence, compact=True):
        return None
    positions = [value.index("的")] if "的" in value else range(2, len(value) - 1)
    for i in positions:
        if min(i, len(compact) - i) < 2:
            continue
        expanded = compact[:i] + "的" + compact[i:]
        if re.search(r"[目标射]的|的[确士哥姐卢]", expanded):
            continue
        spoken = raw[:i] + (raw[i + 1:] if "的" in value else "的" + raw[i:])
        if folded(spoken) in speech and _unique_answer(ref, folded(spoken), speech, evidence):
            return ParticleValue(ref, "", spoken, i)
    return None


def _context_value(ref, item, question, speech, evidence):
    """Join one question predicate and one unique answer without gaps.

    This cannot tell if the prefix is a predicate. The independent reviewer
    must establish that before the original (unmodified) speech can play.
    """
    raw = item["value"]
    value = folded(raw)
    if value in speech or item.get("experience") or item.get("proposal"):
        return None
    if len(value) == len(raw):
        if particle := _particle_value(ref, item, speech, evidence):
            return particle
        # Prefer the longest actual answer. Never remove a trailing qualifier,
        # glue disjoint fragments together, or reduce an answer to one glyph.
        for cut in range(1, len(value) - 1):
            prefix, suffix = value[:cut], value[cut:]
            if not prefix.isalpha() or not suffix.isalnum() or prefix not in question or suffix not in speech:
                continue
            if folded(raw[:cut]) != prefix or folded(raw[cut:]) != suffix:
                continue
            if not _unique_answer(ref, suffix, speech, evidence):
                raise ValueError("missing")
            return ContextValue(ref, raw[:cut], raw[cut:])
        # Chinese locatives can precede the activity. Only allow a complete
        # predicate directly after a location question, never an arbitrary
        # trailing detail that also occurs somewhere in the question.
        for cut in range(len(value) - 2, 1, -1):
            place, activity = value[:cut], value[cut:]
            if not place.isalpha() or not activity.isalpha() or place not in speech:
                continue
            if any(char.isnumeric() or char in "两半年月日周天时分秒每曾已刚没不" for char in activity):
                continue
            if not re.search(r"(?:哪[里儿边]|什么地方)(?:去|来)?" + re.escape(activity)
                             + r"(?=$|[，,。？?！!；;呢呀啊])", question):
                continue
            if (folded(raw[:cut]) == place and folded(raw[cut:]) == activity
                    and _unique_answer(ref, place, speech, evidence)):
                return LocationAnswer(ref, raw[cut:], raw[:cut])
    raise ValueError("missing")


@dataclass(frozen=True)
class Readback:
    line: object
    # Ordered by mention in speech, not by the actor's list of citations.
    omitted: tuple[str, ...] = ()
    contextual: tuple[ContextValue, ...] = ()

    def questions(self, projected):
        spoken = {v.ref: v.spoken for v in self.contextual}
        return [spoken.get(key, projected[key]["value"]) for key in self.omitted]

    def supports(self, owners, projected):
        return list(map(folded, owners)) == [folded(projected[key]["subject"]) for key in self.omitted]


def assess(line, evidence, *, defer=True, trim=True, question=""):
    """Return a candidate. This never adds a citation or grants an action."""
    if line.kind not in ("memory", "history") or not line.refs:
        return Readback(line)
    items = [evidence.get(key) for key in line.refs]
    if not all(items):
        return Readback(line)
    properties = {key: row for key, row in zip(line.refs, items)
                  if row.get("subject") and row.get("attribute") and row.get("value")}
    if not properties:
        return Readback(line)
    contextual = []
    if question and defer:
        query, reply = folded(question), folded(line.speech)
        for key, row in properties.items():
            joined = _context_value(key, row, query, reply, evidence)
            if joined:
                contextual.append(joined)
                # Only the local owner check sees the shortened surface form.
                # The reviewer still receives the complete source record.
                properties[key] = dict(row, value=joined.spoken)
        contextual.sort(key=lambda item: reply.index(folded(item.spoken)))
    # A relationship or observation may still need the rest of the reply.
    speech, missing = _prefix(line.speech, list(properties.values()), evidence,
                              trim=trim and not contextual and len(properties) == len(items), defer=defer,
                              question=folded(question))
    line = line.model_copy(update={"speech": speech}) if speech != line.speech else line
    refs = {folded(item["value"]): key for key, item in properties.items()}
    omitted = tuple(refs[value] for value in missing) or tuple(v.ref for v in contextual)
    return Readback(line, omitted, tuple(contextual))


def property_readback(line, evidence):
    """Offline callers have no independent reviewer to resolve an ellipsis."""
    return assess(line, evidence, defer=False).line
