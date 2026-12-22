"""Bind model proposals to indivisible player clauses, never to a generated biography."""
import re
from typing import Literal

from pydantic import Field, StrictInt

from . import semantic
from .contracts import Data
from .memory.models import ReportSubject
from .story import norm


class Claim(Data):
    index: StrictInt = Field(ge=0, le=31)
    owner: str = Field(min_length=1, max_length=20)
    preference: str = Field(max_length=32)
    topic: str = Field(max_length=30)
    operation: Literal["add", "update", "correct", "temporary"]


def clauses(line):
    return [s.strip() for s in re.split(r"[，,。；;！!\n]", line) if s.strip()]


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
    parts = clauses(line)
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
        if not owner.isalnum() or owner not in clause or owner in ("他", "她", "別人", "對方", "我們"):
            continue
        own = owner == "我"
        if own and (read.speaker != "self" or clause.count("我") != 1):
            continue
        if not own and (not consent or owner.startswith("你") or not person_key(owner)):
            continue
        if c.preference:
            if c.preference not in semantic.PREFERENCES:
                continue
            scoped = frame.model_copy(update=dict(speaker="self", operation=c.operation,
                                                  preference=c.preference, quote=clause))
            source = req.model_copy(update=dict(input=req.input.model_copy(update=dict(text=clause))))
            statement = semantic.decide(scoped, source, [], now, False).statement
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
            # The game supports one primary preference mutation per turn.
            if result.statement.value:
                return semantic.Decision(reason="multiple_preferences")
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
        # Reframe the narrator without rewriting literal work titles.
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
        for part in clauses(speech):
            text = norm(part)
            if relative in text and "和你" not in text and "跟你" not in text:
                if report.preference not in text and any(v in text for v in personal - {report.preference}):
                    raise ValueError("wrong_speaker")
