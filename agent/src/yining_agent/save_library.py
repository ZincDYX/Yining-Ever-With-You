"""A local game library. HTTP clients only see slot identifiers, never filesystem paths."""

from contextlib import closing
from datetime import datetime
from pathlib import Path
import re
import sqlite3
from threading import RLock

from fastapi import HTTPException

from . import dates
from .contracts import Data, Id
from .coordinator import Coordinator
from .memory import MemoryStore
from .story import DateCommand, DateView


VISIT = re.compile(r"visit-\d{8}_\d{6}_\d{6}")


class SaveEntry(Data):
    id: Id
    label: str
    day: int
    phase: str
    updated: str
    available: bool = True


class SaveList(Data):
    current: Id
    items: list[SaveEntry]


class OpenSave(Data):
    profile_id: Id
    id: Id


class SelectedSave(Data):
    id: Id
    date: DateView


class SaveLibrary:
    """Use a distinct coordinator per open file, sharing only the model and audio service."""

    def __init__(self, root: Coordinator, path):
        self.root = root
        self.lock = RLock()
        self.folder = None
        self.fixed = {}
        self.initial = "original"
        self.active = {}
        if str(path) != ":memory:":
            path = Path(path).resolve()
            # The earlier desktop launcher selected the database before starting the Agent.
            if path.parent.name == "saves" and VISIT.fullmatch(path.stem):
                self.folder = path.parent
                self.fixed["original"] = self.folder.parent / "demo.sqlite3"
                self.initial = path.stem
            elif path.name == "demo.sqlite3":
                self.fixed["original"] = path
                self.folder = path.parent / "saves"
            elif path.parent.name == "player-saves" and path.parent.parent.name == "runtime" and VISIT.fullmatch(path.stem):
                self._runtime(path.parent.parent)
                self.initial = path.stem
            elif path.name in ("chat.sqlite3", "local.sqlite3") and path.parent.name == "runtime":
                self._runtime(path.parent)
                self.initial = "legacy" if path.name == "local.sqlite3" else "original"
            else:
                self.fixed["original"] = path
                self.folder = path.parent / (path.name + ".saves")
        self.opened = {self.initial: root}

    def _runtime(self, folder):
        self.fixed = {"original": folder / "chat.sqlite3", "legacy": folder / "local.sqlite3"}
        self.folder = folder / "player-saves"

    def _files(self):
        files = dict(self.fixed)
        if self.folder and self.folder.is_dir() and self.folder.resolve() == self.folder:
            for path in self.folder.glob("visit-*.sqlite3"):
                if VISIT.fullmatch(path.stem):
                    files[path.stem] = path
        return {key: file for key, file in files.items() if file.is_file() and file.resolve() == file}

    def coordinator(self, slot):
        # Bind the request to the bridge that issued it. A late receipt must
        # never apply to a different save, even after the menu switches.
        with self.lock:
            core = self.opened.get(slot or self.initial)
            if core is None:
                raise HTTPException(404, "save_not_open")
            return core

    @staticmethod
    def _entry(key, file, profile):
        updated = datetime.fromtimestamp(file.stat().st_mtime).strftime("%Y/%m/%d %H:%M:%S")
        label = {"original": "原始存檔", "legacy": "舊版存檔"}.get(key, "未命名")
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True, timeout=.25)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "dates" not in tables and "mem_profiles" not in tables:
                raise ValueError("unknown_save")
            date = db.execute("SELECT day,phase FROM dates WHERE profile=?", (profile,)).fetchone() if "dates" in tables else None
            if "player_identity" in tables:
                row = db.execute("SELECT display_name FROM player_identity WHERE profile=?", (profile,)).fetchone()
                if row and row[0]:
                    label = row[0][:16]
            day, phase = date or (0, "new")
            if phase not in ("new", "playing", "ended", "finished") or type(day) is not int or day < 0:
                raise ValueError("invalid_date")
            return SaveEntry(id=key, label=label, day=day, phase=phase, updated=updated)

    def listing(self, profile, current):
        with self.lock:
            rows = []
            for key, file in self._files().items():
                try:
                    rows.append(self._entry(key, file, profile))
                except (sqlite3.Error, OSError, ValueError, TypeError):
                    rows.append(SaveEntry(id=key, label="無法讀取", day=0, phase="", updated="", available=False))
            if self.folder is None:
                for key, core in self.opened.items():
                    with core.store.transaction() as db:
                        view = dates.snapshot(core, db, profile)
                    rows.append(SaveEntry(id=key, label=view.display_name or "未命名", day=view.day,
                                          phase=view.phase, updated=""))
            rows.sort(key=lambda row: (row.available, row.updated, row.id), reverse=True)
            return SaveList(current=current or self.initial, items=rows)

    def _open(self, path):
        core = Coordinator(MemoryStore(path, self.root.store.clock), self.root.provider,
                           self.root.mode, self.root.source)
        core.preview = self.root.preview
        return core

    def create(self, cmd: DateCommand):
        if cmd.command != "start" or cmd.day != 0 or not cmd.gender:
            raise HTTPException(422, "expected_new_game")
        with self.lock:
            key = datetime.now().strftime("visit-%Y%m%d_%H%M%S_%f")
            if key in self.opened:
                raise HTTPException(409, "save_exists")
            path = ":memory:"
            if self.folder:
                if self.folder.resolve() != self.folder:
                    raise HTTPException(409, "invalid_save_directory")
                self.folder.mkdir(exist_ok=True)
                path = self.folder / (key + ".sqlite3")
                path.touch(exist_ok=False)
            try:
                core = self._open(path)
                with core.store.transaction() as db:
                    view = dates.transition(core, db, cmd)
            except Exception:
                # Only the file reserved above with exclusive creation belongs to us.
                if self.folder:
                    path.unlink(missing_ok=True)
                raise
            return self._activate(key, core, cmd.profile_id, view)

    def select(self, choice: OpenSave):
        with self.lock:
            key, profile = choice.id, choice.profile_id
            core = self.opened.get(key)
            if self.folder:
                path = self._files().get(key)
                if path is None:
                    raise HTTPException(404, "save_missing")
                self._entry(key, path, profile)
                if core is None:
                    core = self._open(path)
            if core is None:
                raise HTTPException(404, "save_missing")
            with core.store.transaction() as db:
                view = dates.snapshot(core, db, profile)
            return self._activate(key, core, profile, view)

    def _activate(self, key, core, profile, view):
        self.opened[key] = core
        self.active[profile] = key
        return SelectedSave(id=key, date=view)

    def monitor(self, profile):
        with self.lock:
            key = self.active.get(profile, self.initial)
            core = self.opened[key]
        with core.store.transaction() as db:
            last = db.execute("SELECT turn FROM turns WHERE profile=? AND trace IS NOT NULL "
                              "AND trace!='' ORDER BY rowid DESC LIMIT 1", (profile,)).fetchone()
        return {"id": key, "turn": last[0] if last else ""}

    def close(self):
        for core in self.opened.values():
            if core is not self.root:
                core.store.close()
