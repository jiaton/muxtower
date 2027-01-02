"""What `watches.py` keeps in SQLite: who watches whom, what each was last told, and its events."""

import json
import logging
from collections import deque
from collections.abc import Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime

from muxtower.infra.db import Database
from muxtower.sessions.finished import Mark
from muxtower.sessions.finished import Told as ToldOf

logger = logging.getLogger("muxtower.watches")

KEEP = 100  # events kept per watcher, for list_events


@dataclass
class Watched:
    name: str
    mark: Mark | None  # None: what was kept cannot be read here, so it is told from now on
    may_remind: bool = True  # not told yet that its watcher started it, nor known never to be
    kept: str | None = None  # the mark as it is written down


@dataclass
class Told:
    number: int
    line: str
    delivered: bool = False


@dataclass
class Watcher:
    watched: dict[str, Watched] = field(default_factory=dict)
    events: deque[Told] = field(default_factory=lambda: deque(maxlen=KEEP))
    held_since: float | None = None  # since when events have waited to be told


def dump(mark: Mark) -> str:
    return json.dumps({"state": mark.state, "cursor": mark.cursor, "told": mark.told.dump()}, sort_keys=True)


def _load(text: str) -> Mark | None:
    try:
        kept = json.loads(text)
        told, state, cursor = ToldOf.load(kept["told"]), kept["state"], kept["cursor"]
    except (KeyError, TypeError, ValueError):
        return None
    if told is None or not isinstance(state, str | None) or not isinstance(cursor, int | None):
        return None
    return Mark(state=state, cursor=cursor, told=told, held=True)  # looked at again, whatever changes


class WatchStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def transaction(self) -> AbstractContextManager[object]:
        return self.db.transaction()

    def load(self) -> dict[str, Watcher]:
        found: dict[str, Watcher] = {}
        with self.db.connect() as conn:
            watches = conn.execute("SELECT * FROM watches").fetchall()
            events = conn.execute("SELECT * FROM watch_events ORDER BY number").fetchall()
        for r in watches:
            if (mark := _load(r["mark"])) is None:
                logger.warning("what %s was told of %s cannot be read: from now on", r["watcher"], r["session_id"])
            watched = Watched(r["name"], mark, bool(r["may_remind"]), r["mark"])
            found.setdefault(r["watcher"], Watcher()).watched[r["session_id"]] = watched
        for r in events:
            found.setdefault(r["watcher"], Watcher()).events.append(Told(r["number"], r["line"], bool(r["delivered"])))
        return found

    def keep(self, watcher: str, session_id: str, name: str, mark: str, may_remind: bool) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO watches (watcher, session_id, name, mark, may_remind) VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT (watcher, session_id) DO UPDATE SET name = excluded.name, mark = excluded.mark,"
                " may_remind = excluded.may_remind",
                (watcher, session_id, name, mark, int(may_remind)),
            )

    def drop(self, watcher: str, session_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM watches WHERE watcher = ? AND session_id = ?", (watcher, session_id))

    def forget(self, watcher: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM watches WHERE watcher = ?", (watcher,))
            conn.execute("DELETE FROM watch_events WHERE watcher = ?", (watcher,))

    def next_number(self) -> int:
        """Past every number there ever was, also of a watcher that is forgotten."""
        with self.db.connect() as conn:
            row = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'watch_events'").fetchone()
        return int(row["seq"]) + 1 if row else 1

    def add(self, watcher: str, number: int, at: datetime, line: str) -> None:
        """Its oldest go, past `KEEP`."""
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO watch_events (number, watcher, at, line) VALUES (?, ?, ?, ?)",
                (number, watcher, at.isoformat(), line),
            )
            conn.execute(
                "DELETE FROM watch_events WHERE watcher = ? AND number <= (SELECT number FROM watch_events"
                " WHERE watcher = ? ORDER BY number DESC LIMIT 1 OFFSET ?)",
                (watcher, watcher, KEEP),
            )

    def delivered(self, numbers: Iterable[int]) -> None:
        with self.db.connect() as conn:
            conn.executemany("UPDATE watch_events SET delivered = 1 WHERE number = ?", [(n,) for n in numbers])
