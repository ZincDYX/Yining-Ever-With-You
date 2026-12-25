"""Bind model proposals to indivisible player clauses, never to a generated biography."""
import re
from typing import Literal

from pydantic import Field, StrictInt

from . import semantic
from .contracts import Data
from .memory.models import ReportSubject
from .memory.subjects import bound_to
from .story import norm


class Claim(Data):
    index: StrictInt = Field(ge=0, le=31)
    owner: str = Field(min_length=1, max_length=20)
    preference: str = Field(max_length=32)
    topic: str = Field(max_length=30)
    operation: Literal["add", "update", "correct", "temporary"]


def clauses(line):
    return [s.strip() for s in re.split(r"[，,。；;！!\n]", line) if s.strip()]


def same_subject(line, parts):
    return (len(parts) == 2
            and "我" not in parts[1] and bound_to("我", parts[0])
            and not re.search(r"[他她你妳們们]|(?<!小)[說说]|朋友|室友|同學|同学|家人|同事|表妹|妹妹", line)
            and not re.search(r"[。！？!;；]", line.rstrip("。！!")))


def rename_continuation(line, parts):
    # This only identifies an evidence boundary. A model must propose the edit.
    return (same_subject(line, parts)
            and re.fullmatch(r"(?:現在|现在|如今)?(?:改叫|改名為|改名为|改成叫|改叫做)\w{1,16}", parts[1])
            and re.search(r"(?:名字|名稱|名称|改名|取名|更名)", parts[0]))


def source_parts(line, claims):
    """Locate model-selected boundaries in a transcript without punctuation.

    Only accept distinct, ordered subjects anchored in the original string.
    Keep every character, including negation and qualifiers, in the source.
    """
    parts = clauses(line)
    if len(claims) == 1 and claims[0].owner == "我" and same_subject(line, parts):
        # Keep a name-bearing continuation with the object. The reader can
        # select either the noun or its new value. Never infer another claim.
        full = line.rstrip("。！!")
        claim = claims[0]
        if claim.index == 1:
            return [parts[0], full]
        if (claim.index == 0 and not claim.preference and claim.operation in ("add", "update", "correct")
                and rename_continuation(line, parts)):
            return [full, parts[1]]
    if len(parts) != 1 or len(claims) < 2 or not parts[0].startswith(claims[0].owner):
        return parts
    if [c.index for c in claims] != list(range(len(claims))):
        return parts
    raw = parts[0]
    starts = [0]
    for previous, claim in zip(claims, claims[1:]):
        offset = starts[-1] + len(previous.owner)
        if raw.count(claim.owner, offset) != 1:
            return parts
        starts.append(raw.index(claim.owner, offset))
    return [raw[start:end] for start, end in zip(starts, starts[1:] + [len(raw)])]


def addressee(owner):
    """Translate the address label for the actor. Stored quotes remain untouched."""
    return "你" + owner[1:] if owner.startswith("我") else owner


def person_key(owner):
    return norm(owner).removeprefix("我").removeprefix("的")


def resolve(read, req, frame, now, consent):
    """Use the existing preference validator, scoped to one exact clause.
    Claims have no authority to issue actions, promises, or relationship events.
    """
    line = req.input.text.strip()
    parts = source_parts(line, read.claims)
    result = semantic.Decision()
    if (read.speaker not in ("self", "other") or read.confidence < .88
            or read.event != "none" or read.action != "none" or read.page_choice != "none"
            or read.quote != line or semantic.AMBIGUOUS.search(line)
            or semantic.PRIVATE.search(line) or semantic.INSTRUCTION.search(line)):
        return result
    seen = set()
    indices = set()
    proposed = []
    for c in read.claims:
        if c.index >= len(parts) or c.index in indices:
            return semantic.Decision(reason="ambiguous_owners")
        indices.add(c.index)
        owner = c.owner
        clause = parts[c.index]
        span = bound_to(owner, clause)
        if span is None:
            return semantic.Decision(reason="ambiguous_owners")
        own = owner == "我"
        if own and read.speaker != "self":
            continue
        if not own and (not consent or owner.startswith("你") or not person_key(owner)):
            continue
        if c.preference:
            if c.preference not in semantic.PREFERENCES or c.preference in clause[span[0]:span[1]]:
                continue
            scoped = frame.model_copy(update=dict(speaker="self", operation=c.operation,
                                                  preference=c.preference, quote=clause))
            source = req.model_copy(update=dict(input=req.input.model_copy(update=dict(text=clause))))
            statement = semantic.decide(scoped, source, [], now, False, attributed=True).statement
            if not statement.value:
                continue
            category = statement.key
        else:
            if not c.topic.isalnum() or c.topic.lower() in ("none", "null"):
                continue
            category = "detail_" + norm(c.topic)
        slot = (person_key(owner), category)
        if slot in seen:
            return semantic.Decision(reason="ambiguous_owners")
        seen.add(slot)
        if own and c.preference:
            # A duplicate owner/category has already been rejected above.
            if result.statement.value:
                result.additional += (statement,)
            else:
                result.statement = statement
            continue
        if not consent or c.operation == "temporary" or len(clause) > 96:
            continue
        if own:
            key, report = "topic_" + norm(c.topic), None
        else:
            key = "report_" + person_key(owner) + "." + category
            report = ReportSubject(owner=owner, preference=c.preference)
        proposed.append(semantic.NoteWrite(key, clause, c.operation.upper(), report))
    result.notes = tuple(proposed)
    return result


def described(record):
    """Render a speaker-safe fact, retaining the exact source for independent review."""
    if record.report:
        who = addressee(record.report.owner)
        if record.report.preference:
            return f"{who}的偏好是{record.report.preference}（由對方轉述）"
        return f"{who}的事，對方轉述「{record.value}」"
    if record.kind == "preference":
        kind = {"music": "音樂", "drink": "飲品", "book": "讀物"}.get(record.key, "")
        return f"你的{kind}{'暫時選擇' if record.expires_at else '偏好'}是{record.value}"
    if record.kind == "note" and record.source_kind == "attributed_user_statement":
        # If both sides are present, replacing only first person collapses
        # the two roles. Keep the exact quotation, including titles.
        if any(p in record.value for p in ("你", "妳")):
            return f"玩家對以寧的原話（我指玩家，你指以寧）「{record.value}」"
        spans = re.split(r"(《[^》]*》)", record.value)
        return "對方告訴你：" + "".join(
            part if i % 2 else part.replace("我", "你") for i, part in enumerate(spans))
    return record.content


def verify_owners(speech, candidates, decision):
    """Veto explicit ownership reversals. Never synthesize or replace speech."""
    reports = [m.report for m in candidates if m.report and m.status == "active"]
    reports.extend(n.report for n in decision.notes if n.report)
    for report in reports:
        relative = person_key(report.owner)
        if not relative:
            continue
        if re.search("我(?:的)?" + re.escape(relative), norm(speech)):
            raise ValueError("wrong_speaker")
        if not report.preference:
            continue
        personal = {m.value for m in candidates if m.kind == "preference" and m.status == "active"}
        if decision.statement.value:
            personal.add(decision.statement.value)
            personal.update(s.value for s in decision.additional)
        for part in clauses(speech):
            text = norm(part)
            if relative in text and "和你" not in text and "跟你" not in text:
                if report.preference not in text and any(v in text for v in personal - {report.preference}):
                    raise ValueError("wrong_speaker")


def verify_values(speech, refs, candidates):
    """Reject a recalled value from the wrong version, even with extra valid citations."""
    selected = [candidates[int(ref[1:])] for ref in refs]
    # Open-ended personal notes are verbatim player quotations. Unlike a
    # reported statement, the speaker of "I" cannot be the character here.
    if (selected and all(m.kind == "note" and not m.report and m.key.startswith("topic_") for m in selected)
            and "我" in speech and not any(p in speech for p in ("你", "妳"))):
        # A first-person reaction can accompany a vocative. Restrict the
        # mechanical veto to clauses which actually reuse the player's words.
        sources = [norm(m.value) for m in selected]
        for part in clauses(re.sub(r"《[^》]*》", "", speech)):
            phrase = norm(part)
            if "我" in phrase and any(phrase[i:i+2] in s for s in sources for i in range(len(phrase)-1)):
                raise ValueError("wrong_speaker")
    aliases = semantic.POLICY.aliases
    values = {m.value for m in selected if m.kind == "preference"}
    values.update(m.report.preference for m in selected if m.report and m.report.preference)
    if not values:
        return
    text = norm(speech)
    personal = {m.value for m in selected if m.kind == "preference"}
    reported = {m.report.preference for m in selected if m.report and m.report.preference}
    if personal and reported and len(values) > 1 and not any(p in text for p in ("你", "妳")):
        # Listing only the two values can silently invert the order in the question.
        raise ValueError("ambiguous_attribution")
    present = {v for v in semantic.PREFERENCES if norm(v) in text}
    present.update(value for alias, value in aliases.items() if norm(alias) in text)
    for category in semantic.POLICY.values.values():
        if values.intersection(category) and (present - values).intersection(category):
            raise ValueError("contradicted_preference")
