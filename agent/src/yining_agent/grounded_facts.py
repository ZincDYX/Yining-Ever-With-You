"""Bind one reading's disclosures to the current utterance and ledger snapshot."""
from collections import Counter
import re
from typing import Literal

from pydantic import Field

from . import semantic
from .acting import safe_text
from .contracts import Data
from .memory.anchors import PREFERENCE_LABELS, folded, locate, open_preference, preference
from .memory.facts import EXPERIENCE, PROPOSAL, owner_key, preference_slot, unique_owner
from .memory.ledger import Assertion
from .memory.statements import normalize
from .memory.subjects import bound_to


class Fact(Data):
    quote: str = Field(min_length=1, max_length=600)
    domain: Literal["attribute", "drink", "music", "book", "experience", "proposal"] = "attribute"
    subject: str = Field(min_length=1, max_length=40)
    attribute: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=96)
    operation: Literal["add", "update", "correct", "temporary"] = "add"
    previous: str = Field(default="", max_length=16)
    antecedent: str = Field(default="", max_length=600)


FACT_RULES = """
facts 是玩家本輪明確透露的長期資料，每人每項分開。沒有就填 []。不可依以寧的回答寫入。
先選原文分句 quote（units 中的 u 編號），再依該句判斷 domain。只保留明確肯定的資訊。
attribute 表示持續的個人屬性、習慣、喜好或物件特徵。只有飲品、音樂、讀物三類偏好分別標 drink、music、book。
experience 僅限過去實際發生的獨立經歷。proposal 僅限玩家明確提議兩人共同進行的未來活動。
提問、假設、否定、引語、指令、虛構、隱私、歸屬不清不記。不要把喜好記成經歷，或把臨時動作當長期屬性。
subject 和 value 必須從該句連續逐字摘錄，沿用玩家第一人稱。本人只填「我」，親友連所有格一起摘，不能改稱呼。
attribute 填完整物件和特徵，value 只摘新值。只有單數代詞明確指向緊鄰前句時，antecedent 填前一句 u 編號並從該句摘 subject。
operation 無舊項用 add，臨時用 temporary。若 memory 有同人同屬性的有效舊值，改變用 update，撤回舊說用 correct，
previous 必填該記錄 e 編號，沿用其 domain 和 attribute。經歷更正沿用 topic 作 value。經歷、提議超過300字不可截短。
previous 和 antecedent 不適用填空字串。四個標識勿混用，subject 是原詞，quote、antecedent 是 u 編號，previous 是 e 編號。
"""


_CLAUSE = re.compile(r"[^，,；;。！？!?]+")
_END = re.compile(r"[。！？!?]")
_UNASSERTED = re.compile(r"假设|假装|扮演|虚构|编造|转述|台词|演戏|想象|故事里|[『』‘’]|吗$|是否|是不是")
_NEGATED = re.compile(r"(?:不(?:再|是)?|并非|没有|讨厌|拒绝)(?:太)?(?:喜欢|偏好|爱|想)?(?:喝|吃|听|看|读|叫|选|要)?$")


def _asserted_span(text, start, end):
    # Do not accept a quote trimmed inside a question, role-play or condition.
    # A new addressee after the disclosed clause can have a separate question.
    prefix = _END.split(text[:start])[-1]
    tail = text[end:]
    stop = _END.search(tail)
    suffix = tail[:stop.end()] if stop else tail
    if (re.match(r"[，,；;]\s*(?:那|而)?[你妳他她]", suffix)
            and not re.search(r"(?:记得|确定|确认)了?[吗吧么]?[？?]?$", folded(suffix.strip()))):
        suffix = ""
    scope = prefix + text[start:end] + suffix
    return not semantic.AMBIGUOUS.search(semantic.norm(scope)) and not _UNASSERTED.search(folded(normalize(scope)))


def _source(fact, text):
    """Check the clause containing the value, including context omitted by a short quote."""
    quote = locate(fact.quote.strip(), text)
    value = locate(fact.value.strip(), quote)
    if not value or text.count(quote) != 1 or quote.count(value) != 1:
        return None
    start = text.index(quote)
    left, right = text[:start].rstrip(), text[start + len(quote):].lstrip()
    if ((left and _CLAUSE.fullmatch(left[-1]))
            or (right and _CLAUSE.fullmatch(quote[-1]) and _CLAUSE.fullmatch(right[0]))):
        return None
    offset = start + quote.index(value)
    clauses = list(_CLAUSE.finditer(text))
    index = next((i for i, m in enumerate(clauses) if m.start() <= offset and offset + len(value) <= m.end()), None)
    if index is None:
        return None
    clause = clauses[index]
    before = text[clause.start():offset]
    if _NEGATED.search(folded(normalize(before))):
        return None
    source = clause
    if fact.antecedent:
        # A link must point to the actual preceding clause. Never guess a
        # referent from the nearest saved name or an earlier dialogue turn.
        previous = fact.antecedent.strip().rstrip("，,；;。！!")
        if not index:
            return None
        source = clauses[index - 1]
        original = source.group().strip()
        pronouns = re.findall(r"[他她它牠](?![们們])", before)
        if (not original or locate(previous, original) != original or len(pronouns) != 1
                or fact.subject.strip() == "我" and pronouns[0] in "他她"):
            return None
    if not _asserted_span(text, source.start(), clause.end()):
        return None
    # Only reports keep the text itself. A broad property citation must never
    # turn a sibling's disclosure or a trailing question into a saved excerpt.
    if fact.domain in ("experience", "proposal") and (
            len(quote) > 300 or quote.rstrip("，,；;。！!").strip() != clause.group().strip()):
        return None
    subject = locate(fact.subject.strip(), source.group())
    owner = bound_to(subject, source.group())
    if (not owner or not owner_key(subject)
            or not fact.antecedent and (subject not in quote or value in subject)
            or subject in ("它", "牠", "他們", "她們", "他们", "她们")):
        return None
    if fact.antecedent:
        # A singular pronoun does not select a member of a coordinated subject.
        joins = ("、", "和", "與", "与", "或")
        if source.group()[:owner[0]].rstrip().endswith(joins) or source.group()[owner[1]:].lstrip().startswith(joins):
            return None
    return subject, value, quote


def _assertion(fact, req, book, consent):
    source = _source(fact, req.input.text)
    key = fact.attribute.strip()
    if not source or not key or not safe_text(key):
        return None
    subject, value, quote = source
    domain, op = fact.domain, fact.operation
    key = PREFERENCE_LABELS.get(domain, key)
    prior = book.handles.get(fact.previous) if fact.previous else None
    if op in ("update", "correct"):
        if (not prior or prior not in book.rows or prior.profile_id != req.profile_id or prior.day > req.date_number
                or prior.status != "active" or prior.expires_at or prior.source_kind == PROPOSAL
                or prior.kind not in ("preference", "note") or prior.kind == "note" and not consent):
            return None
        owner = prior.binding.subject if prior.binding else "我"
        if owner_key(subject) != owner_key(owner) and unique_owner(book.rows, subject) != owner_key(owner):
            return None
        subject = owner
        if (domain == "experience") != (prior.source_kind == EXPERIENCE):
            return None
        if domain == "experience":
            # The evidence exposes the topic and source, never the retrieval label.
            if not prior.binding or folded(prior.binding.literal) != folded(value):
                return None
            key = prior.binding.attribute
        elif not preference_slot(prior) and (not prior.binding or
                folded(normalize(prior.binding.attribute)) != folded(normalize(key))):
            return None
    elif fact.previous:
        return None
    previous = prior.id if prior else ""
    if domain in ("experience", "proposal"):
        if not consent or subject not in quote or fact.antecedent or op in ("update", "temporary"):
            return None
        if domain == "proposal":
            if subject != "我" or op != "add":
                return None
            return Assertion(subject, "共同活動提議", value, op, excerpt=quote, proposal=True)
        return Assertion(subject, key, value, op, previous, excerpt=quote)

    category = note_domain = ""
    if domain in PREFERENCE_LABELS:
        typed, canonical = preference(key, value, domain_id=domain)
        if not typed and not open_preference(key, value, domain):
            return None
        if subject == "我":
            if typed:
                category, value = typed, canonical
            else:
                note_domain = domain
    if prior and preference_slot(prior) != (category or note_domain):
        return None
    if not consent and not category:
        return None
    return Assertion(subject, key, value, op, previous, category, note_domain=note_domain)


def _slot(fact):
    if fact.excerpt:
        return "report", fact.previous or fact.excerpt
    return (owner_key(fact.subject), fact.category or fact.note_domain or folded(normalize(fact.attribute)),
            fact.operation == "temporary")


def fact_results(req, facts, book, consent) -> tuple[Assertion | None, ...]:
    """Keep each source index, including invalid proposals and duplicate writes."""
    player = req.input
    if (not facts or player.source not in ("text", "asr")
            or player.confidence is not None and player.confidence < .7
            or not safe_text(player.text) or not safe_text(normalize(player.text))):
        return (None,) * len(facts)
    rows = [_assertion(f, req, book, consent) if f is not None else None for f in facts]
    distinct = set(rows) - {None}
    counts = Counter(map(_slot, distinct))
    for i, row in enumerate(rows):
        if row is None or row not in distinct or counts[_slot(row)] != 1:
            rows[i] = None
        else:
            distinct.remove(row)
    return tuple(rows)


def accepted_facts(req, facts, book, consent) -> tuple[Assertion, ...]:
    return tuple(row for row in fact_results(req, facts, book, consent) if row is not None)
