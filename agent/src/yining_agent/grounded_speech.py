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


def _covered(speech, expected, holders, values):
    """A single owner may be implicit. Multiple owners each require a local mention."""
    multiple = len({owner for _, owner in expected}) > 1
    found = set()
    for clause in re.split(r"[，,。！？!?；;]", speech):
        start = 0
        for match in values.finditer(clause):
            before = clause[start:match.start()]
            start = match.end()
            value = match.group()
            for owner in _owners(holders, before, clause[start:]):
                if owner == "@other" and not multiple and (value, "我") not in expected:
                    continue
                found.add((value, owner))
    if not found <= expected:
        raise ValueError("wrong_owner")
    return not multiple or found == expected


def _prefix(text, items, evidence, *, trim, defer):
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
    if _covered(words, expected, holders, values):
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


def _context_value(ref, item, question, speech, evidence):
    """Join a literal question prefix and a unique spoken suffix without gaps.

    This cannot tell if the prefix is a predicate. The independent reviewer
    must establish that before the original (unmodified) speech can play.
    """
    raw = item["value"]
    value = folded(raw)
    if value in speech or item.get("experience") or item.get("proposal"):
        return None
    if len(value) == len(raw):
        # Prefer the longest actual answer. Never remove a trailing qualifier,
        # glue disjoint fragments together, or reduce an answer to one glyph.
        for cut in range(1, len(value) - 1):
            prefix, suffix = value[:cut], value[cut:]
            if not prefix.isalpha() or not suffix.isalnum() or prefix not in question or suffix not in speech:
                continue
            if folded(raw[:cut]) != prefix or folded(raw[cut:]) != suffix:
                continue
            if (speech.find(suffix) != speech.rfind(suffix) or any(
                    key != ref and other.get("attribute") and suffix in folded(other.get("value") or "")
                    for key, other in evidence.items())):
                break
            return ContextValue(ref, raw[:cut], raw[cut:])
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
                              trim=trim and not contextual and len(properties) == len(items), defer=defer)
    line = line.model_copy(update={"speech": speech}) if speech != line.speech else line
    refs = {folded(item["value"]): key for key, item in properties.items()}
    omitted = tuple(refs[value] for value in missing) or tuple(v.ref for v in contextual)
    return Readback(line, omitted, tuple(contextual))


def property_readback(line, evidence):
    """Offline callers have no independent reviewer to resolve an ellipsis."""
    return assess(line, evidence, defer=False).line
