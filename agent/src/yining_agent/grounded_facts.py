"""Bind one reading's disclosures to the current utterance and ledger snapshot."""
from collections import Counter
import re
from typing import Literal

from pydantic import Field, ValidationError

from . import semantic
from .acting import safe_text
from .contracts import Data
from .memory.anchors import PREFERENCE_LABELS, folded, locate, open_preference, preference
from .memory.facts import EXPERIENCE, PROPOSAL, owner_key, preference_slot, unique_owner
from .memory.ledger import Assertion
from .memory.statements import normalize
from .memory.subjects import bound_to, possessive


class Fact(Data):
    quote: str = Field(min_length=1, max_length=600)
    domain: Literal["attribute", "drink", "music", "book", "experience", "proposal"] = "attribute"
    subject: str = Field(min_length=1, max_length=40)
    attribute: str = Field(min_length=1, max_length=40)
    value: str = Field(min_length=1, max_length=96)
    operation: Literal["add", "update", "correct", "temporary"] = "add"
    previous: str = Field(default="", max_length=16)
    antecedent: str = Field(default="", max_length=600)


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


def assertion_key(fact):
    # A proof is specific to the person, exact source and selected revision.
    field = ("revision", fact.previous) if fact.previous else (fact.domain, fact.attribute)
    return fact.quote, fact.antecedent, fact.subject, fact.value, fact.operation, field


def continuation(fact, text):
    """Locate a possible zero subject inside one assertion. No ownership grant here."""
    if fact.domain in ("proposal", "experience"):
        return ""
    return _continued_owner(fact, text)


def _continued_owner(fact, text):
    value = locate(fact.value.strip(), fact.quote)
    if (fact.operation != "add" or fact.previous
            or not value or text.count(fact.quote) != 1 or fact.quote.count(value) != 1
            or locate(fact.subject, fact.quote) or not fact.subject.isalnum()):
        return ""
    if _NEGATED.search(folded(normalize(fact.quote.partition(value)[0]))):
        return ""
    start = text.index(fact.quote)
    end = start + len(fact.quote)
    if not _asserted_span(text, start, end):
        return ""
    # The subject can follow a time/place phrase, even across a comma.
    # It must be unique in this sentence, never just the nearest saved person.
    sentence = _END.split(text[:start])[-1]
    if not sentence.rstrip().endswith(("，", ",")) or len(sentence) > 200 or "\n" in sentence:
        return ""
    tail = text[end:].lstrip(" \t")
    if tail and _CLAUSE.fullmatch(tail[0]):
        return ""
    parts = [p.strip() for p in re.split("[，,]", sentence.rstrip()[:-1])]
    owner = locate(fact.subject, sentence)
    if not 1 <= len(parts) <= 3 or not all(parts) or not owner or folded(sentence).count(folded(owner)) != 1:
        return ""
    head = next(part for part in parts if owner in part)
    if not bound_to(owner, head) or fact.antecedent and fact.antecedent != head:
        return ""
    left, _, right = head.partition(owner)
    rest = folded(sentence.replace(owner, "", 1) + fact.quote)
    if (re.search(r'[我你妳他她它牠您咱们、；;：:「」『』“”"说]', rest)
            or re.search(r"[和跟与或及给替让问向对把被]\s*$", folded(left))
            or re.match(r"\s*[和跟与或及]", folded(right))
            or left and not right.strip()):
        return ""
    return head


def questionable_tail(text, quote):
    """Only a separately verified assertion may survive a later uncertain clause."""
    if not quote or text.count(quote) != 1:
        return False
    start = text.index(quote)
    end = start + len(quote)
    tail = text[end:]
    stop = _END.search(tail)
    if not re.match(r"[,，;；]\s*\S", tail) or _asserted_span(text, start, end):
        return False
    remainder = tail[1:stop.start() if stop else None].lstrip()
    return bool((stop and stop[0] in "?？" or semantic.AMBIGUOUS.match(semantic.norm(remainder)))
                and _asserted_span(text[:end], start, end))


def personal_account(fact, text):
    """A candidate for a separate ownership check, never authority by itself."""
    if (fact.domain != "experience" or fact.operation != "add" or fact.previous
            or fact.subject != "我" or len(text) > 96
            or fact.antecedent and not _continued_owner(fact, text)
            or not bound_to("我", text) or not _asserted_span(text, 0, len(text))
            or re.search(r"[?？「」『』“”他她你妳]|我們|我们", text)):
        return False
    clauses = [m.group().strip() for m in _CLAUSE.finditer(text)]
    return (1 < len(clauses) <= 4 and text.count(fact.value) == 1
            and any(fact.value in part and "我" not in part for part in clauses))


def _source(fact, text, grants):
    """Check the clause containing the value, including context omitted by a short quote."""
    quote = locate(fact.quote.strip(), text)
    value = locate(fact.value.strip(), quote)
    if not value or text.count(quote) != 1 or quote.count(value) != 1:
        return None
    if (quote == text and assertion_key(fact) in grants and personal_account(fact, text)):
        # Preserve the whole verified utterance, including its first-person
        # context. Never insert a guessed pronoun into the player's words.
        return "我", value, text, text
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
    if fact.antecedent and assertion_key(fact) in grants and continuation(fact, text) == fact.antecedent:
        # The independent reader attested both the owner and this exact
        # predicate. Store the property, never the whole surrounding sentence.
        return fact.subject, value, quote, fact.antecedent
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
                or fact.subject.strip() == "我" and pronouns[0] in "他她"
                or possessive(re.sub(r"[他她]", "我", before))):
            return None
    boundary = text
    if (not fact.antecedent and assertion_key(fact) in grants and questionable_tail(text, quote)
            and clause.group().strip() == quote):
        # A second reader isolated a declarative clause. Never trim the
        # prefix, question inside the quote, original negation or owner.
        boundary = text[:clause.end()]
    if not _asserted_span(boundary, source.start(), clause.end()):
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
    return subject, value, quote, source.group()


def _owner_span(clause, subject, owner):
    """A unique saved alias cannot overrule a different full name in the source."""
    if subject == "我":
        return True
    before, _, after = clause.strip().partition(subject)
    short, full = owner_key(subject), owner_key(owner)
    # Inspect the whole leading noun phrase, allowing the speaker's possessive
    # and the original role to be omitted. Do not guess a role from a name.
    _, possessive, role = before.rpartition("我")
    if not subject.startswith("我") and owner_key(possessive + role + subject) not in (short, full):
        return False
    # A shortened role can also hide a different name on its right.
    if short != full and full.startswith(short):
        tail = folded(normalize(after))
        return not tail or tail.startswith(("的", full[len(short):]))
    return True


def _predecessor(book, handle, subject):
    if not isinstance(handle, str) or not handle or not isinstance(subject, str):
        return None
    prior = book.handles.get(handle)
    if (not prior or prior not in book.rows or handle not in book.evidence
            or prior.status != "active" or prior.expires_at
            or prior.source_kind == PROPOSAL or prior.kind not in ("preference", "note")):
        return None
    if not prior.binding:
        # Legacy preferences belong to the player. Unattributed notes have no known owner.
        return prior if prior.kind == "preference" and subject == "我" else None
    owner = prior.binding.subject
    if prior.binding.until is not None or (subject == "我") != (owner == "我"):
        return None
    if owner_key(subject) != owner_key(owner) and unique_owner(book.rows, subject) != owner_key(owner):
        return None
    return prior


def reviewed_revision(item, book) -> Fact | None:
    """Restore the reviewed field. fact_results still checks the new wording, date and consent."""
    if not isinstance(item, dict) or item.get("operation") not in ("update", "correct"):
        return None
    prior = _predecessor(book, item.get("previous"), item.get("subject"))
    if not prior:
        return None
    domain = "experience" if prior.source_kind == EXPERIENCE else preference_slot(prior) or "attribute"
    attribute = prior.binding.attribute if prior.binding else PREFERENCE_LABELS.get(domain)
    # A missing classifier may inherit the verified slot. A contradictory one cannot.
    proposed = item.get("domain")
    if proposed in PREFERENCE_LABELS and domain == "attribute":
        if not attribute or folded(attribute) != folded(PREFERENCE_LABELS[proposed]):
            return None
        domain = proposed
    if (proposed and proposed != domain and
            (proposed != "attribute" or domain == "experience")):
        return None
    try:
        return Fact.model_validate(dict(item, domain=domain, attribute=attribute))
    except ValidationError:
        return None


def _assertion(fact, req, book, consent, grants):
    source = _source(fact, req.input.text, grants)
    key = fact.attribute.strip()
    if not source or not key or not safe_text(key):
        return None
    subject, value, quote, clause = source
    domain, op = fact.domain, fact.operation
    key = PREFERENCE_LABELS.get(domain, key)
    prior = None
    if op in ("update", "correct"):
        prior = _predecessor(book, fact.previous, subject)
        if (not prior or prior.profile_id != req.profile_id or prior.day > req.date_number
                or prior.kind == "note" and not consent):
            return None
        owner = prior.binding.subject if prior.binding else "我"
        if not _owner_span(clause, subject, owner):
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


def fact_results(req, facts, book, consent, *, grants=frozenset()) -> tuple[Assertion | None, ...]:
    """Keep each source index, including invalid proposals and duplicate writes."""
    player = req.input
    if (not facts or player.source not in ("text", "asr")
            or player.confidence is not None and player.confidence < .7
            or not safe_text(player.text) or not safe_text(normalize(player.text))):
        return (None,) * len(facts)
    rows = [_assertion(f, req, book, consent, grants) if f is not None else None for f in facts]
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
