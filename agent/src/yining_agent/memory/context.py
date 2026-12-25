"""Turn-local evidence directory. A handle is valid only for one snapshot."""
from dataclasses import dataclass
from math import log

from .. import agenda, attribution
from .ledger import at, identity, slot
from .retrieval import _tokens
from .statements import normalize


def weighted(query, rows):
    """Sparse recall over raw text AND model-produced entity / relation labels."""
    words = _tokens(query)
    # A single input can describe several owners. Its full quotation belongs
    # to provenance, not to the search document of every sibling fact.
    documents = [_tokens(r.content if r.binding else r.content + r.value) for r in rows]
    counts = {w: sum(w in doc for doc in documents) for w in words}

    def score(i):
        overlap = words & documents[i]
        return sum(len(w)**2 * log(1 + len(rows) / counts[w]) for w in overlap) / (1 + len(documents[i]))**.45
    return [rows[i] for i in sorted(range(len(rows)), key=score, reverse=True)]


@dataclass
class Directory:
    rows: list
    events: list
    handles: dict
    evidence: dict
    goals: dict
    day: int

    def eligible(self, period, day):
        if period == "day" and not 1 <= day <= self.day:
            return {}
        allowed = {r.id for r in at(self.rows, period, day)}
        return {h: r for h, r in self.handles.items() if r.id in allowed}

    def ambiguous(self, text, record):
        # No suffix-only proof. Same display name with two relationship labels
        # remains ambiguous unless the player actually specified one of them.
        if not record.binding:
            return False
        name = identity(record.binding.subject)
        names = {identity(m.binding.subject) for m in self.rows if m.binding}
        query = normalize(text)
        groups = {}
        for owner in names:
            if len(owner) >= 2 and owner[-2:] in query:
                groups.setdefault(owner[-2:], set()).add(owner)
        for candidates in groups.values():
            if len(candidates) < 2:
                continue
            specified = {x for x in candidates if x in query}
            if not specified or name in candidates - specified:
                return True
        # Without an explicit subject an unqualified homonym cannot be
        # resolved by two model calls choosing the same arbitrary record.
        return name not in query and any(
            x != name and len(x) >= 2 and x[-2:] == name[-2:] for x in names)


def directory(db, profile, rows, query, day, consent, now):
    visible = [m for m in rows if m.status in ("active", "superseded")
               and m.valid_from <= now and (not m.expires_at or m.expires_at > now)
               and (consent or m.kind != "note")]
    events = agenda.events(visible, consent)
    goals = agenda.goals(db, profile, visible, day) if consent else {}
    days = {r.turn_id: r.perspective.date for r in visible if r.perspective}
    info = {r.id: item for r, item in events}
    facts = [m for m in visible if m.kind in ("preference", "note")]
    # Expand complete version chains for the highest-scoring properties first.
    ordered = weighted(query, facts)
    ranked = list(dict.fromkeys(slot(m) for m in ordered))
    indexed = {s: [] for s in ranked}
    for row in facts:
        indexed[slot(row)].append(row)
    chosen = []
    for s in ranked:
        if len(chosen) >= 36:
            break
        chain = indexed[s]
        chosen.extend(chain if len(chain) <= 16 else chain[:15] + chain[-1:])
    objects = [m for m in visible if m.kind == "episode" and m.observation]
    chosen.extend(weighted(query, objects)[:6])
    pending = [m for m, item in events if item["status"] in ("unresolved", "open")]
    chosen.extend(weighted(query, pending)[:8])
    chosen.extend(weighted(query, [m for m, _ in events if m not in pending])[:8])
    handles = {f"e{i}": r for i, r in enumerate(chosen)}
    evidence = {}
    for handle, row in handles.items():
        if row.id in info:
            evidence[handle] = info[row.id]
            continue
        data = dict(day=row.day or days.get(row.turn_id, 0), status=row.status)
        if row.binding:
            b = row.binding
            data.update(subject=b.subject, owner="玩家本人" if identity(b.subject) == "我" else identity(b.subject),
                        attribute=b.attribute, value=b.literal, until=b.until)
        else:
            data["source"] = attribution.described(row)
        evidence[handle] = data
    return Directory(visible, events, handles, evidence, goals, day)
