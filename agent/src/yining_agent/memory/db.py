"""Migrations own only the mem_ namespace within the coordinator's database."""

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator
from uuid import uuid4

from .models import Clock

# Separate schema marker to avoid trampling user_version used by the coordinator.
_MIGRATIONS = (
    (
        "CREATE TABLE mem_profiles (profile_id TEXT PRIMARY KEY)",
        """CREATE TABLE mem_sessions (
             profile_id TEXT NOT NULL REFERENCES mem_profiles ON DELETE CASCADE,
             session_id TEXT NOT NULL, PRIMARY KEY(profile_id, session_id))""",
        """CREATE TABLE mem_records (
             id TEXT PRIMARY KEY, profile_id TEXT NOT NULL, session_id TEXT NOT NULL,
             payload TEXT NOT NULL,
             FOREIGN KEY(profile_id,session_id)
                REFERENCES mem_sessions(profile_id,session_id) ON DELETE CASCADE)""",
        "CREATE INDEX mem_records_profile ON mem_records(profile_id)",
        """CREATE TABLE mem_seen (
             profile_id TEXT NOT NULL REFERENCES mem_profiles ON DELETE CASCADE,
             category TEXT NOT NULL, ref TEXT NOT NULL, outcome TEXT NOT NULL,
             PRIMARY KEY(profile_id, category, ref))""",
    ),
    (
        """CREATE TABLE mem_revisions (
             memory_id TEXT NOT NULL REFERENCES mem_records(id) ON DELETE CASCADE,
             operation TEXT NOT NULL, changed_at TEXT NOT NULL,
             source_session TEXT NOT NULL, source_turn TEXT NOT NULL)""",
        "CREATE INDEX mem_revisions_record ON mem_revisions(memory_id)",
    ),
)


def migrate(db: sqlite3.Connection) -> None:
    """Apply forward-only migrations inside the caller's write transaction."""
    db.execute("CREATE TABLE IF NOT EXISTS mem_schema (version INTEGER PRIMARY KEY)")
    version = db.execute("SELECT COALESCE(MAX(version), 0) FROM mem_schema").fetchone()[0]
    if version < 0 or version > len(_MIGRATIONS):
        raise RuntimeError("unsupported_memory_schema")
    for n, statements in enumerate(_MIGRATIONS[version:], version + 1):
        for sql in statements:
            db.execute(sql)
        db.execute("INSERT INTO mem_schema VALUES (?)", (n,))


class Transaction(sqlite3.Connection):
    """Parsed values live only as long as this connection, including during previews."""

    def records(self, rows, validate):
        if not hasattr(self, "_parsed"):
            self._parsed = {}
        # Query SQLite every time. total_changes does not rewind after ROLLBACK TO.
        for (payload,) in rows:
            if payload not in self._parsed:
                self._parsed[payload] = validate(payload)
            yield self._parsed[payload]

    def close(self):
        self._parsed = {}
        super().close()


class Database:
    def __init__(self, path: str | Path, clock: Clock | None):
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.path = str(path)
        self._memory = self.path == ":memory:"
        self._anchor = None
        if self._memory:
            self.path = f"file:{uuid4().hex}?mode=memory&cache=shared"
            self._anchor = self._connect()
        else:
            Path(path).parent.mkdir(exist_ok=True, parents=True)
        with self.transaction() as db:
            migrate(db)

    def close(self) -> None:
        """Release the shared in-memory test DB. File handles close per transaction."""
        if self._anchor is not None:
            self._anchor.close()
            self._anchor = None

    def now(self) -> datetime:
        stamp = self.clock()
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError("timezone_required")
        return stamp.astimezone(timezone.utc)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None, uri=self._memory,
                             factory=Transaction)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        return db

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """One atomic unit for persistence and plan changes, rolling back on errors."""
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
