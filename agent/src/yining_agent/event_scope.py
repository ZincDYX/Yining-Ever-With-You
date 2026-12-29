"""Bind recalled occurrences to verified handles, never to lexical similarity.

The independent reader names a domain and a relative time window only. It
cannot choose a memory ID. Only player turns occupy the speaking positions.
Missing or unreviewed positions must not shift to the most recent *stored*
fact, which might describe a different visit or a different person.
"""
from dataclasses import dataclass
from typing import Literal

from .memory.facts import EXPERIENCE


EventDomain = Literal["any", "relationship", "life", "scene"]
EventWindow = Literal["any", "previous_visit", "previous_last", "last_turn", "current_visit"]

EVENT_INSTRUCTION = """
只依本輪原話獨立辨別要回想的同一件事情，不猜那件事的內容。即使還問現在的感受，也保留回憶的範圍。
event_domain：兩人關係的承諾、坦白、衝突與修復用 relationship；當事人自述已發生的生活經歷用 life；
已執行的室內互動用 scene；其他、不同種類的多件事或無法確定用 any。單純喜好、人物屬性、比較新舊值不用 life。
event_window 限制玩家當時告知或雙方互動的時間，不是故事本身發生的年月。
上次約會整場用 previous_visit；明指上次約會最後、臨走前那次發言用 previous_last；
緊接這句之前的玩家發言用 last_turn；這場約會用 current_visit。更早、泛指以前、未指明或比較多個時段用 any。
未問回憶時兩項都填 any。這些限定絕不能用作發生過某件事的證據。
"""


@dataclass(frozen=True)
class Position:
    handles: frozenset[str] = frozenset()
    pending: bool = False


@dataclass(frozen=True)
class EventHistory:
    """Turn-local coordinates only, safe to discard on the next snapshot."""

    day: int
    previous_last: Position
    last_turn: Position
    domains: dict[str, list[str]]

    def hints(self):
        def describe(position):
            return dict(handles=sorted(position.handles), pending=position.pending)

        return dict(day=self.day, previous_last=describe(self.previous_last),
                    last_turn=describe(self.last_turn), domains=self.domains)


def domain(row):
    if row.kind == "relationship":
        return "relationship"
    if row.kind == "episode":
        return "scene"
    if row.kind == "note" and row.source_kind == EXPERIENCE:
        return "life"
    return "attribute"


def _verified(book):
    """A relationship label can describe the mood even when its proof was withheld."""
    for key, row in book.handles.items():
        item = book.evidence.get(key)
        if not item or (row.kind == "relationship" and not item.get("source", "").strip()):
            continue
        yield key, row, item


def snapshot(db, req, book):
    """Call inside the consented evidence transaction, before starting inference."""
    visible = [(key, row, item) for key, row, item in _verified(book) if row.profile_id == req.profile_id]

    def last(day):
        if day < 1:
            return None
        # Use the admitted turn even if it failed before producing a trace.
        # The journal supplies no text, only the existence of a pending job.
        result = db.execute("""
            SELECT session,turn,pending,channel FROM (
                SELECT t.session,t.turn,t.rowid AS seq,j.turn_id IS NOT NULL AS pending,
                       CASE WHEN json_valid(t.trace) THEN json_extract(t.trace,'$.source') END AS channel
                FROM turns t LEFT JOIN mem_input_journal j
                  ON j.profile_id=t.profile AND j.turn_id=t.turn AND j.session_id=t.session
                 AND j.date_number=t.date_number
                WHERE t.profile=? AND t.date_number=? AND t.turn<>? AND t.status<>'erased'
            )
            WHERE pending OR channel IS NULL OR channel IN ('text','asr')
            ORDER BY seq DESC LIMIT 1
        """, (req.profile_id, day, req.turn_id)).fetchone()
        if not result:
            return None
        session, turn, pending, channel = result
        if not channel and not pending:
            # A crash can leave no trace after the input retention period.
            # An unknown position may not redirect a question to older records.
            return Position()
        keys = frozenset(k for k, row, item in visible if (row.session_id, row.turn_id) == (session, turn)
                         and item.get("day") in (None, 0, day))
        return Position(keys, bool(pending))

    previous = last(req.date_number - 1) or Position()
    domains = {}
    for handle, record, _ in visible:
        domains.setdefault(domain(record), []).append(handle)
    return EventHistory(req.date_number, previous, last(req.date_number) or previous, domains)


def filter_evidence(evidence, allowed):
    """Never turn an ambiguous set of parents into one authoritative link."""
    visible = {k: v for k, v in evidence.items() if k in allowed}
    for key, item in visible.items():
        if (item.get("parents") and not set(item["parents"]) <= visible.keys()
                or item.get("linked_origin") and item["linked_origin"].get("ref") not in visible):
            visible[key] = {k: v for k, v in item.items() if k not in {"parents", "linked_origin"}}
    return visible


@dataclass(frozen=True)
class EventBinding:
    domain: EventDomain
    window: EventWindow
    allowed: frozenset[str]
    pending: bool

    @property
    def missing(self):
        return not self.allowed

    def accepts(self, refs):
        # An empty answer may express uncertainty. Its actual words are
        # still reviewed; this method never grants permission by itself.
        return set(refs) <= self.allowed

    def restrict(self, view):
        evidence = filter_evidence(view.get("evidence", {}), self.allowed)
        scope = dict(domain=self.domain, window=self.window, pending=self.pending, missing=not evidence)
        return dict(view, evidence=evidence, event_scope=scope)


def bind(book, source):
    """Narrow an existing directory. Never add, promote or re-date a fact."""
    if not source or not any(k == "memory" for k, _ in getattr(source, "questions", ())):
        return None
    category = getattr(source, "event_domain", "any")
    window = getattr(source, "event_window", "any")
    if category == window == "any":
        return None
    history = getattr(book, "event_history", None)
    position = None
    if window in ("previous_last", "last_turn"):
        position = getattr(history, window, Position())
    day = book.day - 1 if window == "previous_visit" else book.day if window == "current_visit" else None
    allowed = set()
    for key, row, item in _verified(book):
        if category != "any" and domain(row) != category:
            continue
        if day is not None and (day < 1 or item.get("day") != day):
            continue
        if position is not None and key not in position.handles:
            continue
        allowed.add(key)
    return EventBinding(category, window, frozenset(allowed), bool(position and position.pending))
