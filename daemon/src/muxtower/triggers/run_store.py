"""Timers' runs as kept on the hub (`trigger_runs`, migration 076): a run's row is the claim of its planned time."""

import json
import logging
import sqlite3
from collections.abc import Iterable
from datetime import datetime
from enum import Enum, StrEnum
from typing import Any

from muxtower.infra.db import Database
from muxtower.teams.repository import TEXT_KEPT
from muxtower.triggers.event_store import EventStore
from muxtower.triggers.plan_store import moment, stamp
from muxtower.triggers.plans import NEW_REASONS, SHOWN_RUNS, RunBy, RunReason, RunResult, RunState, TriggerRun

logger = logging.getLogger("muxtower.triggers")

KEPT_RUNS = 500  # per trigger, its newest
STOPPED = 0  # the `round` of one that was skipped because it would go round again
# The run with the highest number of each name: kept whatever goes, so that no number is given twice to a name.
_LAST_NUMBERS = (
    "SELECT id FROM (SELECT id, MAX(number) FROM trigger_runs WHERE number IS NOT NULL GROUP BY name)"  # its very row
)


class Clear(StrEnum):
    """How far a run's fresh start has come (`fresh_runs.py`)."""

    CLEARING = "clearing"  # marked, before anything is typed
    STARTED = "started"
    CLEARED = "cleared"
    FAILED = "failed"
    NEEDLESS = "needless"  # nothing was there to clear: the run goes in, and nothing is said of it


def waits_again(run: TriggerRun) -> bool:
    """A reminder that no device took yet (`reminders.py`). Any other run that waits has no number."""
    return run.state is RunState.WAITING and run.number is not None


def counts(run: TriggerRun) -> bool:
    """Whether it counts toward its plan's end: its time came, or an event set it off. Not the owner's Run now."""
    return run.by is not RunBy.NOW


def _why(reason: RunReason | str | None) -> dict[str, str | None]:
    """Its columns: a word that a daemon from before does not know stands apart, or the run would end there."""
    new = reason in NEW_REASONS
    return {"reason": None if new else reason, "waits": reason if new else None}


def _run(r: sqlite3.Row) -> TriggerRun:
    return TriggerRun(
        id=r["id"], trigger_id=r["trigger_id"], name=r["name"], number=r["number"], by=r["by"],
        planned_at=datetime.fromisoformat(r["planned_at"]), session_id=r["session_id"], state=r["state"],
        result=r["result"], handed_at=moment(r["handed_at"]), ended_at=moment(r["ended_at"]), late=bool(r["late"]),
        reason=r["waits"] or r["reason"], times=r["times"], detail=r["detail"],
        fresh=r["fresh"] if r["fresh"] in (Clear.CLEARED, Clear.FAILED) else None,
        round=r["round"] or None, stopped="round" if r["round"] == STOPPED else None,
    )  # fmt: skip


class Taken(Enum):
    """Why a time cannot be claimed."""

    TIME = "time"  # it has, or had, a run
    PLACE = "place"  # another run of the trigger waits or goes
    CHAIN = "chain"  # the trigger is among those that led to it: A → B → A stops after one round


class RunStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.events = EventStore(db)
        self._told: set[int] = set()  # those not readable, logged once each

    def _read(self, rows: Iterable[sqlite3.Row]) -> list[TriggerRun]:
        """Without those with a word this daemon does not know (a newer one wrote it): one never costs the others."""
        found = []
        for r in rows:
            try:
                found.append(_run(r))
            except ValueError as exc:  # pydantic's too
                if r["id"] not in self._told:
                    self._told.add(r["id"])
                    logger.warning("run %s of trigger %s cannot be read here (%s): left out",
                                   r["id"], r["trigger_id"], type(exc).__name__)  # fmt: skip
        if by_event := [r.id for r in found if r.by is RunBy.EVENT]:
            told = self.events.told(by_event)
            found = [r.model_copy(update={"told": told[r.id]}) if r.id in told else r for r in found]
        return found

    def _first(self, row: sqlite3.Row | None) -> TriggerRun | None:
        return next(iter(self._read([row] if row else [])), None)

    def end_unreadable(self, at: datetime) -> int:
        """At the loop's start: open runs with a word not known here end as not known, so that they do not hold their
        triggers' place. How many."""
        known = [[str(w) for w in words] for words in (RunState, RunReason, RunBy)]
        states, reasons, bys = (",".join("?" * len(words)) for words in known)
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE trigger_runs SET state = ?, result = ?, ended_at = ?, reason = NULL, waits = NULL"  # noqa: S608
                f" WHERE state != ? AND (state NOT IN ({states}) OR COALESCE(waits, reason) NOT IN ({reasons})"
                f" OR by NOT IN ({bys}) OR result IS NOT NULL)",
                (RunState.ENDED, RunResult.NOT_KNOWN, stamp(at), RunState.ENDED, *known[0], *known[1], *known[2]),
            )
            return cur.rowcount

    def claim(
        self, trigger_id: str, name: str, by: RunBy, planned_at: datetime, chain: Iterable[str] = (),
        session_id: str | None = None,
    ) -> TriggerRun | Taken:  # fmt: skip
        """The run of this trigger for this time, waiting; or why there is none.
        `chain`: the triggers that led to it."""
        chain = list(chain)
        if trigger_id in chain:
            return Taken.CHAIN
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO trigger_runs (trigger_id, name, by, planned_at, state, chain, session_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (trigger_id, name, by, stamp(planned_at), RunState.WAITING, json.dumps([*chain, trigger_id]),
                 session_id),
            )  # fmt: skip
            if cur.rowcount != 1:
                had = conn.execute("SELECT 1 FROM trigger_runs WHERE trigger_id = ? AND planned_at = ?",
                                   (trigger_id, stamp(planned_at))).fetchone()  # fmt: skip
                return Taken.TIME if had else Taken.PLACE
            run_id = int(cur.lastrowid or 0)
            self._trim(conn, trigger_id)
            run = self.get(run_id)
            assert run is not None
            return run

    def skip(
        self, trigger_id: str, name: str, planned_at: datetime, at: datetime, reason: RunReason | None, times: int = 1,
        detail: str | None = None, by: RunBy = RunBy.PLAN, came_round: int | None = None,
    ) -> None:  # fmt: skip
        """Planned times that never went in, from `planned_at` on. Right after others skipped for the same reason,
        they are counted on that row."""
        with self.db.transaction() as conn:
            last = conn.execute(
                "SELECT id, by, result, round, COALESCE(waits, reason) AS reason FROM trigger_runs WHERE trigger_id = ?"
                " ORDER BY id DESC LIMIT 1",
                (trigger_id,),
            ).fetchone()
            if last is not None and (last["by"], last["result"], last["reason"], last["round"]) == (
                by,
                RunResult.SKIPPED,
                reason,
                came_round,
            ):
                conn.execute("UPDATE trigger_runs SET times = times + ?, ended_at = ?, detail = ? WHERE id = ?",
                             (times, stamp(at), detail, last["id"]))  # fmt: skip
                return
            why = _why(reason)
            conn.execute(
                "INSERT OR IGNORE INTO trigger_runs (trigger_id, name, by, planned_at, state, result, ended_at, reason,"
                " waits, times, chain, detail, round) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (trigger_id, name, by, stamp(planned_at), RunState.ENDED, RunResult.SKIPPED, stamp(at),
                 why["reason"], why["waits"], times, json.dumps([trigger_id]), detail,
                 came_round),
            )  # fmt: skip
            self._trim(conn, trigger_id)

    def stopped(self, trigger_id: str, name: str, at: datetime, now: datetime) -> None:
        """What would have set it off came straight of its own run: told in its history, and no more."""
        self.skip(trigger_id, name, at, now, None, by=RunBy.EVENT, came_round=STOPPED)

    def drop(self, run_id: int, at: datetime, reason: RunReason, detail: str | None = None, keep: bool = False) -> bool:
        """A run that waits, or stands among the tasks and is not typed yet, will not go in: skipped, counted as
        `skip` does (Run now: in its own row). What it was to tell goes with it; with `keep` it waits for the next
        run, and this one was never there. Whether it was not typed yet."""
        with self.db.transaction() as conn:
            self.give_back(run_id)
            run = self.get(run_id)
            if run is None or run.state is not RunState.WAITING:
                return False
            if run.by is RunBy.NOW:
                return self.set(run_id, [RunState.WAITING], state=RunState.ENDED, result=RunResult.SKIPPED,
                                ended_at=at, reason=reason, detail=detail)  # fmt: skip
            self.events.free(run_id)  # first: `skip` clears away what belongs to no run
            conn.execute("DELETE FROM trigger_runs WHERE id = ?", (run_id,))
            if run.by is RunBy.EVENT:
                if keep:  # told later: nothing was skipped
                    return True
                self.events.drop(run.trigger_id)
            self.skip(run.trigger_id, run.name, run.planned_at, at, reason, detail=detail, by=run.by)
            return True

    def unclaim(self, run_id: int) -> None:
        """One that waits, and has nothing left to tell: as if it had never been."""
        with self.db.connect() as conn:
            conn.execute("DELETE FROM trigger_runs WHERE id = ? AND state = 'waiting' AND by = 'event'", (run_id,))

    def going_in(self) -> set[str]:
        """The sessions a run is typed into, or goes in."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT session_id FROM trigger_runs WHERE state IN ('typing', 'going')").fetchall()
        return {r["session_id"] for r in rows if r["session_id"]}

    def quiet_since(self, session_id: str, at: datetime) -> list[TriggerRun]:
        """Those that ended there since with nothing new, and no other message in their turn, which was read."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_runs WHERE session_id = ? AND result = 'nothing_new' AND others = 0"
                " AND ended_at >= ? ORDER BY ended_at",
                (session_id, stamp(at)),
            ).fetchall()
        return self._read(rows)

    def give_back(self, run_id: int) -> bool:
        """Out of its session's tasks: as if it had never been handed over, its number and its count too, for nobody
        saw them. Never one that is being typed."""
        with self.db.transaction() as conn:
            run = self.get(run_id)
            if run is None or run.state is not RunState.QUEUED:
                return False
            # Ended, not deleted: the id of a deleted one is given out again, and the delivery may hold a copy of it.
            conn.execute(
                "UPDATE team_tasks SET status = 'undeliverable', held_reason = NULL, text = substr(text, 1, ?)"
                " WHERE run_id = ? AND status = 'held'",
                (TEXT_KEPT, run_id),
            )
            if counts(run):
                conn.execute("UPDATE trigger_plans SET runs = MAX(0, runs - 1) WHERE trigger_id = ?", (run.trigger_id,))
            return self.set(run_id, [RunState.QUEUED], state=RunState.WAITING, number=None, handed_at=None, late=0,
                            reason=None)  # fmt: skip

    def no_reminder(self, run_id: int) -> bool:
        """One that waits to be tried again (`waits_again`) is a reminder no more: an ordinary run that waits, its
        number and its count given back, for no device took it."""
        with self.db.transaction() as conn:
            run = self.get(run_id)
            if run is None or not waits_again(run):
                return False
            if counts(run):
                conn.execute("UPDATE trigger_plans SET runs = MAX(0, runs - 1) WHERE trigger_id = ?", (run.trigger_id,))
            return self.set(run_id, [RunState.WAITING], number=None, handed_at=None, late=0, reason=None)

    def not_started(self, run_id: int, reason: RunReason | None = None) -> bool:
        """Its new session was not started, for certain: it waits again, as if it had never been given a number."""
        with self.db.transaction() as conn:
            run = self.get(run_id)
            if run is None or run.state is not RunState.TYPING or run.session_id is not None:
                return False
            if counts(run):
                conn.execute("UPDATE trigger_plans SET runs = MAX(0, runs - 1) WHERE trigger_id = ?", (run.trigger_id,))
            return self.set(run_id, [RunState.TYPING], state=RunState.WAITING, number=None, handed_at=None, late=0,
                            reason=reason)  # fmt: skip

    def skipped_for_sessions(self, trigger_id: str) -> bool:
        """Whether one was, for its sessions at work, since a run last went."""
        last = self.last(trigger_id)
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM trigger_runs WHERE trigger_id = ? AND id > ? AND state = 'ended' AND waits = ? LIMIT 1",
                (trigger_id, last.id if last else 0, RunReason.SESSIONS),
            ).fetchone()
        return row is not None

    def made(self, trigger_id: str) -> list[TriggerRun]:
        """Those that started their session, newest first."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_runs WHERE trigger_id = ? AND made = 1 AND session_id IS NOT NULL"
                " ORDER BY id DESC",
                (trigger_id,),
            ).fetchall()
        return self._read(rows)

    def taken_along(self, old: str, new: str) -> bool:
        """The owner goes on with a session a run started, as another: that one is theirs, never archived here. The run
        goes on there if it is not over."""
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE trigger_runs SET session_id = ?, made = 0 WHERE session_id = ? AND made = 1"
                " AND state != 'ended'",
                (new, old),
            )
            return cur.rowcount > 0

    def has_task(self, run_id: int, task_id: int, to_id: str) -> bool:
        """Whether this is the run's newest task, still held, for that receiver."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id, to_id, status FROM team_tasks WHERE run_id = ? ORDER BY id DESC LIMIT 1", (run_id,)
            ).fetchone()
        return row is not None and (row["id"], row["to_id"], row["status"]) == (task_id, to_id, "held")

    def task_of(self, run_id: int) -> tuple[str | None, bool]:
        """What became of its task (held, delivered, undeliverable; None: it has none), and whether it stands typed
        in the input box, its Enter not taken, which its owner was told then."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT status, typed_id FROM team_tasks WHERE run_id = ? ORDER BY id DESC LIMIT 1", (run_id,)
            ).fetchone()
        return (str(row["status"]), row["typed_id"] is not None) if row else (None, False)

    def carry(self, trigger_id: str, old: str, new: str, typed: bool = True) -> None:
        """Its session goes on as another: so does its open run, and the run's task where it is not typed yet. `typed`
        False: only a run that is not."""
        which = "state != 'ended'" if typed else "state IN ('waiting', 'queued')"
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE team_tasks SET to_id = ? WHERE to_id = ? AND status = 'held' AND run_id IN"  # noqa: S608
                f" (SELECT id FROM trigger_runs WHERE trigger_id = ? AND {which})",
                (new, old, trigger_id),
            )
            conn.execute(
                f"UPDATE trigger_runs SET session_id = ? WHERE trigger_id = ? AND session_id = ? AND {which}",  # noqa: S608
                (new, trigger_id, old),
            )

    def orphans(self) -> set[str]:
        """Triggers that are gone, deleted by an older daemon, which left their runs."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT trigger_id FROM trigger_runs WHERE trigger_id NOT IN (SELECT id FROM triggers)"
                " AND (state != 'ended' OR session_id IS NOT NULL OR number IS NULL)"
            ).fetchall()
        return {r["trigger_id"] for r in rows}

    def _trim(self, conn: Any, trigger_id: str) -> None:
        conn.execute(
            "DELETE FROM trigger_runs WHERE trigger_id = ? AND state = 'ended' AND id NOT IN"  # noqa: S608
            " (SELECT id FROM trigger_runs WHERE trigger_id = ? ORDER BY id DESC LIMIT ?)"
            f" AND id NOT IN ({_LAST_NUMBERS})",
            (trigger_id, trigger_id, KEPT_RUNS),
        )
        self.events.tidy(trigger_id)

    def next_number(self, trigger_id: str, name: str) -> int:
        """Higher than any this trigger or this name ever had. Read in the transaction that gives it."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT MAX(number) AS n FROM trigger_runs WHERE trigger_id = ? OR name = ?", (trigger_id, name)
            ).fetchone()
        return int(row["n"] or 0) + 1

    def set(self, run_id: int, was: Iterable[RunState], **values: Any) -> bool:
        """Changes a run that is still in one of the states `was`; whether it was."""
        states = [str(s) for s in was]
        if "reason" in values:
            values |= _why(values["reason"])
        texts = {k: stamp(v) if isinstance(v, datetime) else v for k, v in values.items()}
        columns = ", ".join(f"{name} = ?" for name in texts)  # names from this code alone, checked below
        assert texts.keys() <= {"number", "name", "session_id", "state", "result", "handed_at", "ended_at", "late",
                                "reason", "waits", "detail", "said", "unread", "held_push", "fresh",
                                "fresh_at", "seen_wrote_at", "made", "chain", "others", "round"}  # fmt: skip
        with self.db.connect() as conn:
            cur = conn.execute(
                f"UPDATE trigger_runs SET {columns} WHERE id = ? AND state IN ({','.join('?' * len(states))})",  # noqa: S608
                (*texts.values(), run_id, *states),
            )
            if cur.rowcount == 1 and values.get("state") is RunState.ENDED:
                self.events.over(run_id)
            return cur.rowcount == 1

    def get(self, run_id: int) -> TriggerRun | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM trigger_runs WHERE id = ?", (run_id,)).fetchone()
        return self._first(row)

    def chain(self, run_id: int) -> list[str]:
        with self.db.connect() as conn:
            row = conn.execute("SELECT chain FROM trigger_runs WHERE id = ?", (run_id,)).fetchone()
        return [str(t) for t in json.loads(row["chain"])] if row else []

    def of(self, trigger_id: str, limit: int = SHOWN_RUNS, before: int | None = None) -> list[TriggerRun]:
        """Newest first."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_runs WHERE trigger_id = ? AND (? IS NULL OR id < ?) ORDER BY id DESC LIMIT ?",
                (trigger_id, before, before, limit),
            ).fetchall()
        return self._read(rows)

    def in_session(self, session_id: str, limit: int, before: int | None = None) -> list[TriggerRun]:
        """Those handed over to it, newest first."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_runs WHERE session_id = ? AND handed_at IS NOT NULL AND (? IS NULL OR id < ?)"
                " ORDER BY id DESC LIMIT ?",
                (session_id, before, before, limit),
            ).fetchall()
        return self._read(rows)

    def open(self) -> list[TriggerRun]:
        """Every run that has not ended, oldest first."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM trigger_runs WHERE state != 'ended' ORDER BY id").fetchall()
        return self._read(rows)

    def open_of(self, trigger_id: str) -> TriggerRun | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM trigger_runs WHERE trigger_id = ? AND state != 'ended' ORDER BY id DESC LIMIT 1",
                (trigger_id,),
            ).fetchone()
        return self._first(row)

    def lasts(self) -> dict[str, TriggerRun]:
        """Each trigger's last run that ended and was not skipped."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_runs WHERE id IN (SELECT MAX(id) FROM trigger_runs"
                " WHERE state = 'ended' AND result != 'skipped' GROUP BY trigger_id)"
            ).fetchall()
        return {r.trigger_id: r for r in self._read(rows)}

    def last(self, trigger_id: str) -> TriggerRun | None:
        """That one of one trigger."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM trigger_runs WHERE trigger_id = ? AND state = 'ended' AND result != 'skipped'"
                " ORDER BY id DESC LIMIT 1",
                (trigger_id,),
            ).fetchone()
        return self._first(row)

    def ended(self, trigger_id: str, limit: int) -> list[TriggerRun]:
        """Its last runs that went in and ended, newest first."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_runs WHERE trigger_id = ? AND state = 'ended' AND result != 'skipped'"
                " ORDER BY id DESC LIMIT ?",
                (trigger_id, limit),
            ).fetchall()
        return self._read(rows)

    # --- how it ends, and is told (`results.py`): never shown -----------------------------------------

    def _kept(self, run_id: int, column: str) -> Any:
        with self.db.connect() as conn:
            row = conn.execute(f"SELECT {column} FROM trigger_runs WHERE id = ?", (run_id,)).fetchone()  # noqa: S608
        return row[column] if row else None

    def clear_of(self, run_id: int) -> tuple[Clear | None, datetime | None]:
        """How far its fresh start has come, and when it was marked. A word not known here: it did not work."""
        word = self._kept(run_id, "fresh")
        known = Clear(word) if word in set(Clear) else Clear.FAILED if word else None
        return known, moment(self._kept(run_id, "fresh_at"))

    def seen_wrote(self, run_id: int) -> datetime | None:
        """When the owner last wrote in its session, as they saw it when they pressed Run now: cleared all the same."""
        return moment(self._kept(run_id, "seen_wrote_at"))

    def clears(self) -> dict[int, tuple[str, Clear, datetime]]:
        """Of the open runs: whose session starts fresh for it, or did, how far that is, and since when."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, session_id, fresh, fresh_at FROM trigger_runs WHERE state != 'ended'"
                " AND fresh IN ('clearing', 'started', 'cleared') AND session_id IS NOT NULL AND fresh_at IS NOT NULL"
            ).fetchall()
        return {r["id"]: (r["session_id"], Clear(r["fresh"]), datetime.fromisoformat(r["fresh_at"])) for r in rows}

    def said(self, run_id: int) -> str | None:
        """Its agent's own word of it: nothing_new or done."""
        said: str | None = self._kept(run_id, "said")
        return said

    def was_unread(self, run_id: int) -> bool:
        return bool(self._kept(run_id, "unread"))

    def delivered(self, run_id: int) -> tuple[bool, str | None, datetime | None]:
        """Whether its task was delivered, its message as typed (`prompt_digest`), and the failure it was sent after."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT status, prompt, failed_before FROM team_tasks WHERE run_id = ? ORDER BY id DESC LIMIT 1",
                (run_id,),
            ).fetchone()
        if row is None or row["status"] != "delivered":
            return False, None, None
        return True, row["prompt"], moment(row["failed_before"])

    def held_pushes(self) -> dict[str, list[TriggerRun]]:
        """Finishes still to be pushed, by trigger, oldest first."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_runs WHERE held_push = 1 AND state = 'ended' ORDER BY id"
            ).fetchall()
        held: dict[str, list[TriggerRun]] = {}
        for run in self._read(rows):
            held.setdefault(run.trigger_id, []).append(run)
        return held

    def holds_push(self, run_id: int) -> bool:
        return bool(self._kept(run_id, "held_push"))

    def pushed(self, run_ids: list[int]) -> None:
        with self.db.connect() as conn:
            conn.executemany("UPDATE trigger_runs SET held_push = 0 WHERE id = ?", [(i,) for i in run_ids])

    def forget(self, trigger_id: str) -> None:
        """Its trigger is deleted: its history goes, but for what keeps its names' numbers from being given again."""
        with self.db.transaction() as conn:
            conn.execute(
                f"DELETE FROM trigger_runs WHERE trigger_id = ? AND id NOT IN ({_LAST_NUMBERS})",  # noqa: S608
                (trigger_id,),
            )
            conn.execute(
                "UPDATE trigger_runs SET state = 'ended', detail = NULL, session_id = NULL, held_push = 0"
                " WHERE trigger_id = ?",
                (trigger_id,),
            )
            self.events.forget(trigger_id)
