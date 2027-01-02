"""Which triggers led to what a session does now, kept on the hub (`session_causes`): what a run or an agent's message
brings along, so that a trigger that sets itself off by way of others is known.

A message into an idle session takes the place of what was there; into one at work it joins that. The owner's own
writing ends it. That is known by another value of the session's `owner_wrote_at`, never by comparing times: a joined
computer's clock may be off.

Nothing here may hold up or fail a message: an error is logged, and the message goes."""

import functools
import json
import logging
import sqlite3
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Concatenate, ParamSpec, TypeVar

from muxtower.infra.db import Database
from muxtower.nodes.source import SEPARATOR
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import Session
from muxtower.teams.ports import Task
from muxtower.teams.tasks import BOUNCE_LABEL, from_owner
from muxtower.triggers.plan_store import moment, stamp
from muxtower.triggers.run_store import RunStore

logger = logging.getLogger("muxtower.triggers")

KEPT = timedelta(days=30)  # of a session that is listed no more
TAKES_IT_IN = 10.0  # seconds after a message in which its session may still be listed as idle


@dataclass(frozen=True)
class Cause:
    chain: list[str]  # the triggers, in the order they came
    direct: bool  # the last step was a trigger itself, not an agent's message
    owner_at: datetime | None  # when the owner was last seen to write there, by the hub's clock. None: never yet


P = ParamSpec("P")
R = TypeVar("R")


def _logged(otherwise: Callable[[], R]) -> Callable[
    [Callable[Concatenate["Causes", P], R]], Callable[Concatenate["Causes", P], R]
]:  # fmt: skip
    """Whatever goes wrong in it stays in the log: a message waits for none of this."""

    def around(run: Callable[Concatenate["Causes", P], R]) -> Callable[Concatenate["Causes", P], R]:
        @functools.wraps(run)
        def safe(self: "Causes", /, *args: P.args, **kwargs: P.kwargs) -> R:
            try:
                return run(self, *args, **kwargs) if self.is_hub() else otherwise()
            except Exception:
                logger.exception("what led to a message is not kept (%s)", run.__name__)
                return otherwise()

        return safe

    return around


def _nothing() -> None:
    return None


def _not_known() -> "Cause | None":
    return None


def _chain(text: str | None) -> list[str]:
    found: Any = json.loads(text) if text else []
    return [str(t) for t in found] if isinstance(found, list) else []


def _wrote(session: Session | None) -> str | None:
    return stamp(session.owner_wrote_at) if session is not None and session.owner_wrote_at is not None else None


class Causes:
    def __init__(
        self, db: Database, runs: RunStore, find: Callable[[str], Session | None], now: Callable[[], datetime]
    ) -> None:
        self.db, self.runs, self.find, self.now = db, runs, find, now
        self.clock: Callable[[], float] = time.monotonic
        self.is_hub: Callable[[], bool] = lambda: True  # a joined computer keeps none: its hub does
        self._entered: dict[str, float] = {}  # by session: when a message last went in

    # --- asked ---------------------------------------------------------------------------------------

    @_logged(lambda: list[str]())
    def of(self, session_id: str | None) -> list[str]:
        """What led to what this session does now: what its message to another brings along."""
        session = self.find(session_id) if session_id else None
        if session is None:
            return []
        with self.db.transaction() as conn:
            return _chain(self._seen(conn, session.id, _wrote(session))["chain"])

    @_logged(_not_known)
    def cause(self, session_id: str) -> Cause | None:
        """`read`, for one who goes on without it."""
        return self.read(session_id)

    def read(self, session_id: str) -> Cause | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM session_causes WHERE session_id = ?", (session_id,)).fetchone()
        return Cause(_chain(row["chain"]), bool(row["direct"]), moment(row["owner_at"])) if row else None

    # --- a message went in (or may have) -------------------------------------------------------------

    @_logged(_nothing)
    def came(self, task: Task, session: Session | None) -> None:
        """A task, by its delivery. `session`: as it was before; None: not known."""
        if task.run_id is not None:
            self._put(task.to_id, session, self.runs.chain(task.run_id), direct=True)
        elif from_owner(task):
            self._owner(task.to_id, session)
        elif task.from_label != BOUNCE_LABEL:  # that one goes on with what its session was at
            self._put(task.to_id, session, task.chain or [], direct=False)

    @_logged(_nothing)
    def run(self, run_id: int, session_id: str) -> None:
        """A run that started its session, or was found in one: how that one stood before is not known."""
        self._put(session_id, None, self.runs.chain(run_id), direct=True)

    @_logged(_nothing)
    def message(self, sender: str | None, to_id: str, session: Session | None) -> None:
        """An agent's own, typed at once, or the first words of a session it started. `session`: as it was before."""
        self._put(to_id, session, self.of(sender), direct=False)

    @_logged(_nothing)
    def owner(self, to_id: str, session: Session | None) -> None:
        """One of the owner's devices wrote there."""
        self._owner(to_id, session)

    @_logged(_nothing)
    def told(self, node: str, data: object) -> None:
        """A joined computer's `wrote_to`: an agent there typed at once into another session of that computer's, which
        no other way tells of. Believed of its own sessions alone: both are looked for under its name."""
        ends = (data.get("from"), data.get("to")) if isinstance(data, dict) else ()
        sessions = [self.find(f"{node}{SEPARATOR}{end}") for end in ends if isinstance(end, str)]
        sender, to = sessions if len(sessions) == 2 else (None, None)
        if sender is None or to is None:
            logger.warning("%s told of a message between sessions that are not its own", node)
            return
        self._put(to.id, to, self.of(sender.id), direct=False)

    def _owner(self, to_id: str, session: Session | None) -> None:
        with self.db.transaction() as conn:
            self._seen(conn, to_id, _wrote(session))
            self._ended(conn, to_id)
        self._entered[to_id] = self.clock()

    def _put(self, to_id: str, session: Session | None, chain: list[str], direct: bool) -> None:
        last = self._entered.get(to_id)
        idle = session is not None and session.state in (AgentState.IDLE, AgentState.ERROR)
        if last is not None and self.clock() - last < TAKES_IT_IN:
            idle = False
        with self.db.transaction() as conn:
            was = self._seen(conn, to_id, _wrote(session))
            if not idle:
                before = _chain(was["chain"])
                chain = list(dict.fromkeys([*before, *chain]))
                # A session first heard of with this very message was at nothing before it.
                direct = direct and (bool(was["direct"]) or (session is None and not before))
            conn.execute(
                "UPDATE session_causes SET chain = ?, direct = ? WHERE session_id = ?",
                (json.dumps(chain), int(direct), to_id),
            )
        self._entered[to_id] = self.clock()

    # --- the owner was there -------------------------------------------------------------------------

    def _ended(self, conn: sqlite3.Connection, session_id: str) -> None:
        conn.execute(
            "UPDATE session_causes SET chain = '[]', direct = 0, owner_at = ? WHERE session_id = ?",
            (stamp(self.now()), session_id),
        )

    def _seen(self, conn: sqlite3.Connection, session_id: str, wrote: str | None) -> sqlite3.Row:
        """Its row as it stands, with when the owner wrote there (`wrote`, by its machine's clock; None: not said). In
        the caller's transaction."""
        conn.execute(
            "INSERT OR IGNORE INTO session_causes (session_id, chain, wrote_at) VALUES (?, '[]', ?)",
            (session_id, wrote),
        )
        row = self._row(conn, session_id)
        if wrote is not None and row["wrote_at"] != wrote:
            conn.execute("UPDATE session_causes SET wrote_at = ? WHERE session_id = ?", (wrote, session_id))
            if row["wrote_at"] is not None:  # None: its machine has only begun to say so
                self._ended(conn, session_id)
            row = self._row(conn, session_id)
        return row

    @staticmethod
    def _row(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row:
        row: sqlite3.Row = conn.execute("SELECT * FROM session_causes WHERE session_id = ?", (session_id,)).fetchone()
        return row

    @_logged(_nothing)
    def look(self, sessions: Iterable[Session]) -> None:
        """Every session as it is listed: whether the owner wrote there since. Written only on a change."""
        now, listed = self.now(), {s.id: s for s in sessions}
        with self.db.connect() as conn:
            rows = {r["session_id"]: r for r in conn.execute("SELECT * FROM session_causes")}
        for session_id, session in listed.items():
            row, wrote = rows.get(session_id), _wrote(session)
            if row is None or (wrote is not None and wrote != row["wrote_at"]):
                with self.db.transaction() as conn:
                    self._seen(conn, session_id, wrote)
        back = [(sid,) for sid, r in rows.items() if r["gone_at"] is not None and sid in listed]
        gone = [(stamp(now), sid) for sid, r in rows.items() if r["gone_at"] is None and sid not in listed]
        over = [(sid,) for sid, r in rows.items()
                if sid not in listed and (at := moment(r["gone_at"])) is not None and now - at >= KEPT]  # fmt: skip
        if back or gone or over:
            with self.db.transaction() as conn:
                conn.executemany("UPDATE session_causes SET gone_at = NULL WHERE session_id = ?", back)
                conn.executemany("UPDATE session_causes SET gone_at = ? WHERE session_id = ?", gone)
                conn.executemany("DELETE FROM session_causes WHERE session_id = ?", over)

    @_logged(_nothing)
    def settle(self, sessions: Iterable[Session]) -> None:
        """After a look at what sessions did. Where nobody can tell whether the owner wrote, a later turn may be
        theirs: once the run there is over, the next is not taken for that run's."""
        quiet = {s.id for s in sessions if s.owner_wrote_at is None and s.state == AgentState.IDLE}
        with self.db.connect() as conn:
            direct = {r["session_id"] for r in conn.execute("SELECT session_id FROM session_causes WHERE direct = 1")}
        if over := (quiet & direct) - self.runs.going_in():
            with self.db.connect() as conn:
                conn.executemany("UPDATE session_causes SET direct = 0 WHERE session_id = ?", [(s,) for s in over])


def carry(conn: sqlite3.Connection, old: str, new: str, same: bool = True) -> None:
    """A session goes on as another, in the caller's transaction: so does what led to what it does. `same` False: with a
    new conversation, where nothing led to its first turn; only when the owner was last there goes along."""
    if old != new and conn.execute("SELECT 1 FROM session_causes WHERE session_id = ?", (old,)).fetchone():
        conn.execute("DELETE FROM session_causes WHERE session_id = ?", (new,))
        # When the owner wrote is the new one's own to say: a first value there is no change.
        conn.execute(
            "UPDATE session_causes SET session_id = ?, wrote_at = NULL, gone_at = NULL WHERE session_id = ?", (new, old)
        )
        if not same:
            conn.execute("UPDATE session_causes SET chain = '[]', direct = 0 WHERE session_id = ?", (new,))
