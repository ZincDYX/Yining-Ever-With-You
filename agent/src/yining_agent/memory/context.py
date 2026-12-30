"""Turn-local evidence directory. A handle is valid only for one snapshot."""
from dataclasses import dataclass
from functools import cached_property
from itertools import zip_longest
from math import log

from .. import agenda, attribution
from ..event_scope import EventHistory
from .anchors import folded
from .facts import EXPERIENCE, PROPOSAL, family_role, identity, owner_key, property_of
from .ledger import at, timelines, valid_ids
from .retrieval import _tokens
from .statements import normalize


def weighted(query, rows, *, sources=None):
    """Sparse recall over raw text AND model-produced entity / relation labels."""
    words = _tokens(folded(query))

    # A single input can describe several owners. Its full quotation belongs
    # to provenance, not to the search document of every sibling fact.
    def document(row):
        if row.source_kind in (EXPERIENCE, PROPOSAL) and row.binding:
            return row.content + " " + row.binding.attribute
        if row.binding:
            return row.content
        if sources is not None:
            # Equal event types have the same generic label. The only
            # distinguishing evidence is their consent-filtered quotation.
            return row.content + sources[row.id]["source"]
        return row.content + row.value

    documents = [_tokens(folded(document(r))) for r in rows]
    counts = {w: sum(w in doc for doc in documents) for w in words}

    def score(i):
        overlap = words & documents[i]
        relevance = sum(len(w)**2 * log(1 + len(rows) / counts[w]) for w in overlap)
        # Lexical relevance dominates. Do not let recency bypass a validity boundary.
        return (relevance / (1 + len(documents[i]))**.45, rows[i].importance, -i)
    return [rows[i] for i in sorted(range(len(rows)), key=score, reverse=True)]


@dataclass
class Directory:
    rows: list
    events: list
    handles: dict
    evidence: dict
    goals: dict
    day: int
    event_history: EventHistory | None = None

    def eligible(self, period, day):
        if period == "day" and not 1 <= day <= self.day:
            return {}
        allowed = {r.id for r in at(self.rows, period, day)}
        return {h: r for h, r in self.handles.items() if r.id in allowed}

    @cached_property
    def owners(self):
        # Turn-local only. Include owners outside the ranked window so a
        # truncated prompt cannot make a shared short name look unique.
        return frozenset(owner_key(m.binding.subject) for m in self.rows if m.binding)

    def ambiguous(self, text, record):
        """A shared short name or a shared role alone cannot identify a person."""
        if not record.binding:
            return False
        name = owner_key(record.binding.subject)
        names = self.owners
        query = folded(normalize(text))
        if role := family_role(name):
            # Include distinct spellings already stored as separate owners
            # and named or numbered siblings, even outside the prompt window.
            prefixes = tuple(rank + role[0] for rank in ("", *"大小长二三四五六七八九十"))
            if any(other != name and (other.startswith(prefixes) or other.endswith(role)) for other in names):
                return True
        if len(name) >= 2 and name[:2] in query:
            same_role = {x for x in names if x.startswith(name[:2])}
            if len(same_role) > 1:
                # A longer role or a separately mentioned name can still
                # distinguish one person from the others sharing this prefix.
                spans = (part for n in range(2, len(name) + 1) for part in (name[:n], name[-n:]))
                if not any(part in query and sum(part in x for x in same_role) == 1 for part in spans):
                    return True
        peers = {x for x in names if len(x) >= 2 and x[-2:] == name[-2:]}
        if len(peers) < 2:
            return False
        if len(name) <= 2:
            return True
        if name in query:
            # A bare name contained in a longer name cannot disambiguate.
            return any(name != x and name in x and x in query for x in peers)
        matches = {x for x in peers if role_match(x, peers, query)}
        return matches != {name}


def role_match(name, peers, query):
    """A distinctive two-character role can occur separately from the name."""
    role = name[:-2].rstrip("的")
    for i in range(len(role) - 1):
        part = role[i:i + 2]
        if part in query and not any(part in x[:-2] for x in peers if x != name):
            return True
    return False


def diverse_chains(chains, limit=36):
    """Give each property a chance before taking a long tail of revisions."""
    if sum(map(len, chains)) <= limit:
        return [r for chain in chains for r in chain]
    # The current, previous and earliest versions should survive deep timelines.
    ordered = [c[:2] + c[-1:] + c[2:-1] if len(c) > 2 else c for c in chains[:limit]]
    selected = []
    for layer in zip_longest(*ordered):
        selected.extend(r for r in layer if r is not None)
        if len(selected) >= limit:
            break
    return selected[:limit]


def property_window(ordered, groups, query, limit=36):
    """Keep the relevant historical version and its reference points together."""
    coordinates = {r.id: key for key, rows in groups.items() for r in rows}
    chains = [groups[key] for key in dict.fromkeys(coordinates[r.id] for r in ordered)]
    selected = diverse_chains(chains, limit)
    if len(ordered) <= limit:
        return selected
    # Reserve a bounded part of the window for direct hits, even if there
    # are more distinct properties than handles. Preserve the other owners.
    # Explicit owners get a chance even when the same attribute and long
    # literal occur on many people's records. Ranking grants no permission.
    mentioned = {}
    text = folded(normalize(query))
    for chain in chains:
        binding = chain[0].binding
        if binding and owner_key(binding.subject) in text:
            mentioned.setdefault(binding.entity, chain)
            if len(mentioned) == 3:
                break
    anchors = {}
    for chain in [*chains[:3], *mentioned.values()]:
        enduring = [r for r in chain if not r.expires_at]
        temporary = [r for r in chain if r.expires_at and r.status == "active"]
        for row in temporary[:1] + enduring[:2] + enduring[-1:]:
            anchors[row.id] = row
    for row in ordered[:3] + selected:
        anchors[row.id] = row
    return list(anchors.values())[:limit]


def related_sources(chosen, events, limit=8):
    """Expand one hop within the already consented and verified event set."""
    visible = {row.id: row for row, _ in events}
    seen = {row.id for row in chosen}
    extra = []
    for child in chosen:
        if child.id not in visible:
            continue
        for key in child.related_event_ids:
            parent = visible.get(key)
            if parent is None or key in seen or parent.day > child.day:
                continue
            extra.append(parent)
            seen.add(key)
            if len(extra) >= limit:
                return extra
    return extra


def directory(db, profile, rows, query, day, consent, now):
    visible = [m for m in rows if m.status in ("active", "superseded")
               and m.valid_from <= now and (not m.expires_at or m.expires_at > now)
               and (not m.expires_at or m.status == "active")
               and (consent or m.kind != "note")
               and (not m.is_statement or (consent and m.event_quote))]
    events = agenda.events(visible, consent)
    goals = agenda.goals(db, profile, visible, day) if consent else {}
    days = {(r.session_id, r.turn_id): r.perspective.date for r in visible if r.perspective}
    info = {r.id: item for r, item in events}
    facts = [m for m in visible if m.kind in ("preference", "note")]
    # Expand complete version chains for the highest-scoring properties first.
    ordered = weighted(query, facts)
    groups = timelines(facts)
    chosen = property_window(ordered, groups, query)
    # The reader, actor and reviewers see exactly the time windows the
    # ledger will accept, including an override shadowing a usual value.
    windows = {period: valid_ids(groups, period)
               for period in ("current", "usual", "first", "former")}
    objects = [m for m in visible if m.kind == "episode" and m.observation]
    first_shared = {m.key: m.id for m in objects
                    if {"player", "yining"} <= set(m.observation.participants)}
    observations = weighted(query, objects)
    if len(observations) > 6:
        # Reserve both endpoints, even when recent repeats dominate the top hits.
        selected = observations[:4]
        endpoints = [m for m in observations if m.id == first_shared.get(m.key)]
        previous = [m for m in observations if m.day == day - 1]
        for m in (*previous[:1], *endpoints, objects[0], objects[-1], *observations[4:6]):
            if len(selected) >= 6:
                break
            if m not in selected:
                selected.append(m)
        observations = selected
    chosen.extend(observations)
    topics = [m for m in visible if m.kind == "episode" and m.source_kind == "room_topic"]
    seen = set()
    for m in weighted(query, topics):
        key = m.key, m.value, m.day
        if key not in seen:
            chosen.append(m)
            seen.add(key)
        if len(seen) == 8:
            break
    pending = [m for m, item in events if item["status"] in ("unresolved", "open")]
    pending_ids = {m.id for m in pending}
    # Reserve the newest of each serious outstanding issue even after many small requests.
    anchors = [next((m for m in pending if m.value == kind), None) for kind in ("breakup", "betrayal")]
    chosen.extend([m for m in anchors if m])
    ranked = weighted(query, pending, sources=info)
    chosen.extend([m for m in ranked if m not in anchors][:8 - sum(map(bool, anchors))])
    other = [m for m, _ in events if m.id not in pending_ids]
    ranked = weighted(query, other, sources=info)
    if len(ranked) > 8:
        # Leave room for a recent statement even when the question contains
        # no shared words. Keep relevance order within the window. Only
        # event_scope can prove the last player turn.
        latest = {m.day: m.id for m in reversed(other)
                  if m.is_statement and m.day and m.day in (day, day - 1)}
        selected = set(latest.values())
        for m in ranked:
            selected.add(m.id)
            if len(selected) == 8:
                break
        ranked = [m for m in ranked if m.id in selected]
    chosen.extend(ranked[:8])
    if consent:
        chosen.extend(related_sources(chosen, events))
    # Handles are relevance-ranked. Supply chronological order independently
    # for questions such as "what happened last?" even on clock rollbacks.
    order = {row.id: i for i, row in enumerate(reversed(visible), start=1)
             if row.kind in ("episode", "relationship")}
    handles = {f"e{i}": r for i, r in enumerate(chosen)}
    event_handles = {row.id: key for key, row in handles.items() if row.id in info}
    evidence = {}
    for handle, row in handles.items():
        if row.id in info:
            evidence[handle] = dict(info[row.id], order=order[row.id])
            if consent:
                parents = [event_handles[key] for key in row.related_event_ids
                           if key in event_handles and key != row.id
                           and order[key] < order[row.id]]
                if parents:
                    evidence[handle]["parents"] = list(dict.fromkeys(parents))
            continue
        data = dict(day=row.day or days.get((row.session_id, row.turn_id), 0), status=row.status)
        if row.expires_at:
            data["temporary"] = True
        if row.id in order:
            data["order"] = order[row.id]
        if row.source_kind == "room_topic":
            data.update(player_action=row.key, actor="player", target=row.value)
        if row.observation:
            data.update(action=row.key, actor=row.observation.actor, target=row.value,
                        previous_visit=bool(row.day and row.day == day - 1),
                        first_shared=row.id == first_shared.get(row.key),
                        shared={"player", "yining"} <= set(row.observation.participants))
        claim = property_of(row)
        if claim:
            subject = claim["subject"]
            if not claim.get("experience") and not claim.get("proposal"):
                data["valid_for"] = [period for period, ids in windows.items() if row.id in ids]
            data.update(claim, owner="玩家本人" if identity(subject) == "我" else identity(subject))
        else:
            data["source"] = attribution.described(row)
        evidence[handle] = data
    return Directory(visible, events, handles, evidence, goals, day)
