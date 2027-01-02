"""What sessions did, for each trigger that goes by it, until a run tells of it and as long as that run is kept; and
what was last seen of each of those sessions (`events.py` finds it, `engine.py` hands it over)."""

import json
import logging
import sqlite3
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, cast, get_args

from muxtower.infra.db import Database
from muxtower.sessions.finished import Mark
from muxtower.sessions.finished import Told as ToldOf
from muxtower.triggers.plan_store import stamp
from muxtower.triggers.session_events import SHOWN_FIRST, NamedSession, SessionEvent, Told, What

logger = logging.getLogger("muxtower.triggers")

MOST_KEPT = 500  # that wait for a run, per trigger
_WHATS = {*(str(e) for e in SessionEvent), *(a for a in get_args(What) if isinstance(a, str))}


@dataclass(frozen=True)
class KeptEvent:
    id: int
    at: datetime
    trigger_id: str
    session_id: str
    what: str
    name: str
    line: str
    chain: list[str]
    times: int  # more than 1: it also stands for older ones that were let go
    came_round: bool = False  # its own trigger is among those that led to it, by way of an agent's message


def _kept(r: sqlite3.Row) -> KeptEvent:
    return KeptEvent(r["id"], datetime.fromisoformat(r["at"]), r["trigger_id"], r["session_id"], r["what"], r["name"],
                     r["line"], [str(t) for t in json.loads(r["chain"])], r["times"], bool(r["round"]))  # fmt: skip


@dataclass
class Seen:
    """Of one session, for every trigger that goes by it. `mark` None: it was gone."""

    mark: Mark | None
    at: datetime  # up to here it is known what it did, and that nothing of it waits to be told


def dump(mark: Mark) -> str:
    kept = {"state": mark.state, "cursor": mark.cursor, "told": asdict(mark.told), "held": mark.held}
    return json.dumps(kept, sort_keys=True)


def _load(text: str) -> Mark | None:
    """Raises on one that this version cannot read."""
    kept = json.loads(text)
    if kept is None:
        return None
    told, state, cursor = ToldOf.load(kept["told"]), kept["state"], kept["cursor"]
    if told is None or not isinstance(state, str | None) or not isinstance(cursor, int | None):
        raise ValueError("a mark of another version")
    return Mark(state=state, cursor=cursor, told=told, held=bool(kept["held"]))


class EventStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.carried: list[tuple[str, str]] = []  # since the finder last looked, for what it remembers

    # --- events --------------------------------------------------------------------------------------

    def add(
        self,
        trigger_id: str,
        session_id: str,
        what: str,
        at: str,
        name: str,
        line: str,
        chain: Iterable[str] = (),
        came_round: bool = False,
    ) -> bool:
        """False: it is kept already."""
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO trigger_events (trigger_id, session_id, what, at, name, line, chain, round)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (trigger_id, session_id, what, at, name, line, json.dumps(list(chain)), int(came_round)),
            )
            if cur.rowcount != 1:
                return False
            waiting = conn.execute(
                "SELECT id, times, round FROM trigger_events WHERE trigger_id = ? AND run_id IS NULL ORDER BY id",
                (trigger_id,),
            ).fetchall()
            if (over := len(waiting) - MOST_KEPT) > 0:  # the oldest go, counted on the one after them
                conn.execute("DELETE FROM trigger_events WHERE trigger_id = ? AND run_id IS NULL AND id < ?",
                             (trigger_id, waiting[over]["id"]))  # fmt: skip
                conn.execute("UPDATE trigger_events SET times = times + ?, round = MAX(round, ?) WHERE id = ?",
                             (sum(r["times"] for r in waiting[:over]), max(r["round"] for r in waiting[:over]),
                              waiting[over]["id"]))  # fmt: skip
            return True

    def waiting(self, trigger_id: str, run_id: int | None = None) -> list[KeptEvent]:
        """Oldest first: those no run has, and those of `run_id`, which was given back before it went in."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_events WHERE trigger_id = ? AND (run_id IS NULL OR run_id = ?) ORDER BY id",
                (trigger_id, run_id),
            ).fetchall()
        return [_kept(r) for r in rows]

    def of(self, run_id: int) -> list[KeptEvent]:
        """Those this run tells of."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM trigger_events WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
        return [_kept(r) for r in rows]

    def take(self, run_id: int, ids: Iterable[int]) -> None:
        with self.db.connect() as conn:
            conn.executemany("UPDATE trigger_events SET run_id = ? WHERE id = ?", [(run_id, i) for i in ids])

    def delete(self, ids: Iterable[int]) -> None:
        with self.db.connect() as conn:
            conn.executemany("DELETE FROM trigger_events WHERE id = ?", [(i,) for i in ids])

    def drop(self, trigger_id: str) -> None:
        """Those no run has: its owner paused or changed it, or it ended."""
        with self.db.connect() as conn:
            conn.execute("DELETE FROM trigger_events WHERE trigger_id = ? AND run_id IS NULL", (trigger_id,))

    def free(self, run_id: int) -> None:
        """Its run is no more: what it took waits for another."""
        with self.db.connect() as conn:
            conn.execute("UPDATE trigger_events SET run_id = NULL WHERE run_id = ?", (run_id,))

    def over(self, run_id: int) -> None:
        """Its run has ended: who it told of stays, and not what they said."""
        with self.db.connect() as conn:
            conn.execute("UPDATE trigger_events SET line = '' WHERE run_id = ?", (run_id,))

    def tidy(self, trigger_id: str) -> None:
        """Those of runs that are kept no longer."""
        with self.db.connect() as conn:
            conn.execute(
                "DELETE FROM trigger_events WHERE trigger_id = ? AND run_id IS NOT NULL"
                " AND run_id NOT IN (SELECT id FROM trigger_runs WHERE trigger_id = ?)",
                (trigger_id, trigger_id),
            )

    def forget(self, trigger_id: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM trigger_events WHERE trigger_id = ?", (trigger_id,))
            conn.execute("DELETE FROM trigger_nets WHERE trigger_id = ?", (trigger_id,))

    def told(self, run_ids: Iterable[int]) -> dict[int, Told]:
        """What set each of these runs off, where it was an event."""
        ids, rows = list(run_ids), []
        with self.db.connect() as conn:
            for start in range(0, len(ids), 500):
                some = ids[start : start + 500]
                rows += conn.execute(
                    "SELECT run_id, session_id, name, what FROM trigger_events"  # noqa: S608 - only marks are put in
                    f" WHERE run_id IN ({','.join('?' * len(some))}) ORDER BY id",
                    some,
                ).fetchall()
        found: dict[int, tuple[dict[str, str], set[str]]] = {}
        for r in rows:
            names, whats = found.setdefault(r["run_id"], ({}, set()))
            names.setdefault(r["session_id"], r["name"])
            whats.add(r["what"])
        return {run_id: told_of(names, whats) for run_id, (names, whats) in found.items()}

    # --- what was seen -------------------------------------------------------------------------------

    def seen(self) -> dict[str, Seen]:
        """One that cannot be read is left out: a new baseline, and nothing is told."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT session_id, mark, seen_at FROM trigger_marks").fetchall()
        found = {}
        for r in rows:
            try:
                found[r["session_id"]] = Seen(_load(r["mark"]), datetime.fromisoformat(r["seen_at"]))
            except (KeyError, TypeError, ValueError):
                logger.warning("what was seen of session %s cannot be read here: from now on", r["session_id"])
        return found

    def see(self, session_id: str, seen: Seen) -> None:
        mark = dump(seen.mark) if seen.mark is not None else "null"
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO trigger_marks (session_id, mark, seen_at) VALUES (?, ?, ?)"
                " ON CONFLICT (session_id) DO UPDATE SET mark = excluded.mark, seen_at = excluded.seen_at",
                (session_id, mark, stamp(seen.at)),
            )

    def unsee(self, session_ids: Iterable[str]) -> None:
        with self.db.connect() as conn:
            conn.executemany("DELETE FROM trigger_marks WHERE session_id = ?", [(s,) for s in session_ids])

    def names(self, trigger_id: str) -> dict[str, str]:
        """The sessions it names, by id, as each was last called."""
        with self.db.connect() as conn:
            row = conn.execute("SELECT names FROM trigger_nets WHERE trigger_id = ?", (trigger_id,)).fetchone()
        try:
            kept: Any = json.loads(row["names"]) if row else {}
        except ValueError:
            kept = {}
        return {str(k): str(v) for k, v in kept.items()} if isinstance(kept, dict) else {}

    def call(self, trigger_id: str, names: dict[str, str]) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO trigger_nets (trigger_id, names) VALUES (?, ?)"
                " ON CONFLICT (trigger_id) DO UPDATE SET names = excluded.names",
                (trigger_id, json.dumps(names, sort_keys=True)),
            )

    def gone(self, session_ids: Iterable[str]) -> bool:
        """Whether every one of them was seen to be gone."""
        ids = list(session_ids)
        with self.db.connect() as conn:
            kept = {r["session_id"] for r in conn.execute("SELECT session_id FROM trigger_marks WHERE mark = 'null'")}
        return bool(ids) and kept.issuperset(ids)

    def carry(self, old: str, new: str) -> None:
        """A session goes on as another: so does what was seen of it, unless that one was looked at by itself."""
        with self.db.transaction() as conn:
            conn.execute("UPDATE OR IGNORE trigger_marks SET session_id = ? WHERE session_id = ?", (new, old))
            conn.execute("DELETE FROM trigger_marks WHERE session_id = ?", (old,))
        self.carried.append((old, new))


def told_of(names: dict[str, str], whats: set[str]) -> Told:
    """`names`: of each session, by its id, in the order they are told."""
    what = next(iter(whats)) if len(whats) == 1 else None
    first = [NamedSession(session_id=sid, name=name) for sid, name in list(names.items())[:SHOWN_FIRST]]
    return Told(count=len(names), what=cast(What, what) if what in _WHATS else None, first=first)
