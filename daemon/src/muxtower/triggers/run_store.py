"""Timers' runs as kept on the hub (`trigger_runs`, migration 076): a run's row is the claim of its planned time."""

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from muxtower.infra.db import Database
from muxtower.triggers.plan_store import moment, stamp
from muxtower.triggers.plans import SHOWN_RUNS, RunBy, RunReason, RunResult, RunState, TriggerRun

KEPT_RUNS = 500  # per trigger, its newest
# The run with the highest number of each name: kept whatever goes, so that no number is given twice to a name.
_LAST_NUMBERS = (
    "SELECT id FROM (SELECT id, MAX(number) FROM trigger_runs WHERE number IS NOT NULL GROUP BY name)"  # its very row
)


def _run(r: sqlite3.Row) -> TriggerRun:
    return TriggerRun(
        id=r["id"], trigger_id=r["trigger_id"], name=r["name"], number=r["number"], by=r["by"],
        planned_at=datetime.fromisoformat(r["planned_at"]), session_id=r["session_id"], state=r["state"],
        result=r["result"], handed_at=moment(r["handed_at"]), ended_at=moment(r["ended_at"]), late=bool(r["late"]),
        reason=r["reason"], times=r["times"], detail=r["detail"],
    )  # fmt: skip


class RunStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def claim(
        self, trigger_id: str, name: str, by: RunBy, planned_at: datetime, chain: Iterable[str] = (),
        session_id: str | None = None,
    ) -> TriggerRun | None:  # fmt: skip
        """The run of this trigger for this time, waiting; None: that time has one already (or had)."""
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO trigger_runs (trigger_id, name, by, planned_at, state, chain, session_id)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (trigger_id, name, by, stamp(planned_at), RunState.WAITING, json.dumps([*chain, trigger_id]),
                 session_id),
            )  # fmt: skip
            if cur.rowcount != 1:
                return None
            run_id = int(cur.lastrowid or 0)
            self._trim(conn, trigger_id)
        return self.get(run_id)

    def skip(
        self, trigger_id: str, name: str, planned_at: datetime, at: datetime, reason: RunReason, times: int = 1
    ) -> None:
        """Planned times that never went in, from `planned_at` on. Right after others skipped for the same reason,
        they are counted on that row."""
        with self.db.transaction() as conn:
            last = conn.execute(
                "SELECT id, result, reason FROM trigger_runs WHERE trigger_id = ? ORDER BY id DESC LIMIT 1",
                (trigger_id,),
            ).fetchone()
            if last is not None and (last["result"], last["reason"]) == (RunResult.SKIPPED, reason):
                conn.execute("UPDATE trigger_runs SET times = times + ?, ended_at = ? WHERE id = ?",
                             (times, stamp(at), last["id"]))  # fmt: skip
                return
            conn.execute(
                "INSERT OR IGNORE INTO trigger_runs (trigger_id, name, by, planned_at, state, result, ended_at, reason,"
                " times, chain) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (trigger_id, name, RunBy.PLAN, stamp(planned_at), RunState.ENDED, RunResult.SKIPPED, stamp(at), reason,
                 times, json.dumps([trigger_id])),
            )  # fmt: skip
            self._trim(conn, trigger_id)

    def _trim(self, conn: Any, trigger_id: str) -> None:
        conn.execute(
            "DELETE FROM trigger_runs WHERE trigger_id = ? AND state = 'ended' AND id NOT IN"  # noqa: S608
            " (SELECT id FROM trigger_runs WHERE trigger_id = ? ORDER BY id DESC LIMIT ?)"
            f" AND id NOT IN ({_LAST_NUMBERS})",
            (trigger_id, trigger_id, KEPT_RUNS),
        )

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
        texts = {k: stamp(v) if isinstance(v, datetime) else v for k, v in values.items()}
        columns = ", ".join(f"{name} = ?" for name in texts)  # names from this code alone, checked below
        assert texts.keys() <= {"number", "name", "session_id", "state", "result", "handed_at", "ended_at", "late",
                                "reason", "detail"}  # fmt: skip
        with self.db.connect() as conn:
            cur = conn.execute(
                f"UPDATE trigger_runs SET {columns} WHERE id = ? AND state IN ({','.join('?' * len(states))})",  # noqa: S608
                (*texts.values(), run_id, *states),
            )
            return cur.rowcount == 1

    def get(self, run_id: int) -> TriggerRun | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM trigger_runs WHERE id = ?", (run_id,)).fetchone()
        return _run(row) if row else None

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
        return [_run(r) for r in rows]

    def in_session(self, session_id: str, limit: int, before: int | None = None) -> list[TriggerRun]:
        """Those handed over to it, newest first."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_runs WHERE session_id = ? AND handed_at IS NOT NULL AND (? IS NULL OR id < ?)"
                " ORDER BY id DESC LIMIT ?",
                (session_id, before, before, limit),
            ).fetchall()
        return [_run(r) for r in rows]

    def open(self) -> list[TriggerRun]:
        """Every run that has not ended, oldest first."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM trigger_runs WHERE state != 'ended' ORDER BY id").fetchall()
        return [_run(r) for r in rows]

    def open_of(self, trigger_id: str) -> TriggerRun | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM trigger_runs WHERE trigger_id = ? AND state != 'ended' ORDER BY id DESC LIMIT 1",
                (trigger_id,),
            ).fetchone()
        return _run(row) if row else None

    def lasts(self) -> dict[str, TriggerRun]:
        """Each trigger's last run that ended and was not skipped."""
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trigger_runs WHERE id IN (SELECT MAX(id) FROM trigger_runs"
                " WHERE state = 'ended' AND result != 'skipped' GROUP BY trigger_id)"
            ).fetchall()
        return {r["trigger_id"]: _run(r) for r in rows}

    def forget(self, trigger_id: str) -> None:
        """Its trigger is deleted: its history goes, but for what keeps its names' numbers from being given again."""
        with self.db.transaction() as conn:
            conn.execute(
                f"DELETE FROM trigger_runs WHERE trigger_id = ? AND id NOT IN ({_LAST_NUMBERS})",  # noqa: S608
                (trigger_id,),
            )
            conn.execute(
                "UPDATE trigger_runs SET state = 'ended', detail = NULL, session_id = NULL WHERE trigger_id = ?",
                (trigger_id,),
            )
