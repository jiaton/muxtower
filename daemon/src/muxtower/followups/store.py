"""SQLite store for scheduled follow-ups (kept on the hub)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
import secrets
import sqlite3
import threading

from muxtower.errors import Invalid, NotFound
from muxtower.followups.models import (
    DEFAULT_REPEAT_RUNS,
    MAX_INSTRUCTION,
    MAX_PENDING_PER_SESSION,
    MAX_RUNS,
    Followup,
    parse_delay,
)
from muxtower.infra.db import Database
from muxtower.sessions.models import FollowupSummary


def _now() -> datetime:
    return datetime.now(UTC)


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _row(row: sqlite3.Row) -> Followup:
    return Followup(
        id=row["id"],
        session_id=row["session_id"],
        instruction=row["instruction"],
        delay_seconds=int(row["delay_seconds"]),
        next_run_at=datetime.fromisoformat(row["next_run_at"]),
        runs_done=int(row["runs_done"]),
        max_runs=int(row["max_runs"]),
        repeat=bool(row["repeat"]),
        status=row["status"],
        last_error=row["last_error"],
        last_fired_at=_dt(row["last_fired_at"]),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _summary(item: Followup) -> FollowupSummary:
    return FollowupSummary(
        id=item.id,
        instruction=item.instruction,
        delay_seconds=item.delay_seconds,
        next_run_at=item.next_run_at,
        runs_done=item.runs_done,
        max_runs=item.max_runs,
        repeat=item.repeat,
    )


class FollowupStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.changed: Callable[[], object] | None = None
        self._by_session: dict[str, list[FollowupSummary]] | None = None
        self._gen = 0
        self._lock = threading.Lock()

    def _touched(self) -> None:
        with self._lock:
            self._by_session, self._gen = None, self._gen + 1
        if self.changed is not None:
            self.changed()

    def summaries(self, session_id: str) -> list[FollowupSummary]:
        """Pending follow-ups for `session_id`, cached across session listings until changed."""
        with self._lock:
            cached, gen = self._by_session, self._gen
        if cached is None:
            built: dict[str, list[FollowupSummary]] = {}
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM followups WHERE status = 'pending' ORDER BY next_run_at ASC, created_at ASC"
                ).fetchall()
            for row in rows:
                item = _row(row)
                built.setdefault(item.session_id, []).append(_summary(item))
            with self._lock:
                if self._gen == gen:
                    self._by_session = built
            cached = built
        return list(cached.get(session_id, ()))

    def create(
        self,
        session_id: str,
        delay: str | int,
        instruction: str,
        *,
        repeat: bool = False,
        max_runs: int | None = None,
        replace_existing: bool = False,
        now: datetime | None = None,
    ) -> Followup:
        seconds = parse_delay(delay)
        text = instruction.strip()
        if not text:
            raise Invalid("instruction must not be empty")
        if len(text) > MAX_INSTRUCTION:
            raise Invalid(f"instruction is at most {MAX_INSTRUCTION} characters")
        runs = max_runs if max_runs is not None else (DEFAULT_REPEAT_RUNS if repeat else 1)
        if not 1 <= runs <= MAX_RUNS:
            raise Invalid(f"max_runs must be between 1 and {MAX_RUNS}")
        if runs == 1:
            repeat = False
        ts = now or _now()
        next_run = ts + timedelta(seconds=seconds)
        fid = f"fu_{secrets.token_hex(6)}"
        with self.db.transaction() as conn:
            if replace_existing:
                conn.execute(
                    "UPDATE followups SET status = 'cancelled', updated_at = ? "
                    "WHERE session_id = ? AND status = 'pending'",
                    (ts.isoformat(), session_id),
                )
            count = conn.execute(
                "SELECT COUNT(*) FROM followups WHERE session_id = ? AND status = 'pending'",
                (session_id,),
            ).fetchone()[0]
            if count >= MAX_PENDING_PER_SESSION:
                raise Invalid(
                    f"at most {MAX_PENDING_PER_SESSION} pending follow-ups per session "
                    "(cancel one or pass replace_existing=true)"
                )
            conn.execute(
                "INSERT INTO followups (id, session_id, instruction, delay_seconds, next_run_at, "
                "runs_done, max_runs, repeat, status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, 0, ?, ?, 'pending', ?, ?)",
                (
                    fid,
                    session_id,
                    text,
                    seconds,
                    next_run.isoformat(),
                    runs,
                    1 if repeat else 0,
                    ts.isoformat(),
                    ts.isoformat(),
                ),
            )
            created = _row(conn.execute("SELECT * FROM followups WHERE id = ?", (fid,)).fetchone())
        self._touched()
        return created

    def get(self, followup_id: str) -> Followup:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM followups WHERE id = ?", (followup_id,)).fetchone()
        if row is None:
            raise NotFound(f"no follow-up {followup_id!r}")
        return _row(row)

    def list_for_session(self, session_id: str, *, include_finished: bool = False) -> list[Followup]:
        with self.db.connect() as conn:
            if include_finished:
                rows = conn.execute(
                    "SELECT * FROM followups WHERE session_id = ? ORDER BY updated_at DESC LIMIT 20",
                    (session_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM followups WHERE session_id = ? AND status = 'pending' "
                    "ORDER BY next_run_at ASC, created_at ASC",
                    (session_id,),
                ).fetchall()
        return [_row(r) for r in rows]

    def pending_all(self) -> list[Followup]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM followups WHERE status = 'pending' ORDER BY next_run_at ASC, created_at ASC"
            ).fetchall()
        return [_row(r) for r in rows]

    def next_due(self) -> datetime | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT next_run_at FROM followups WHERE status = 'pending' ORDER BY next_run_at ASC LIMIT 1"
            ).fetchone()
        return datetime.fromisoformat(row["next_run_at"]) if row else None

    def defer(self, followup_id: str, next_run_at: datetime, now: datetime | None = None) -> bool:
        ts = now or _now()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE followups SET next_run_at = ?, updated_at = ? WHERE id = ? AND status = 'pending'",
                (next_run_at.isoformat(), ts.isoformat(), followup_id),
            )
            changed = cur.rowcount > 0
        if changed:
            self._touched()
        return changed

    def mark_fired(self, followup_id: str, *, now: datetime | None = None) -> Followup | None:
        """Atomically advance `runs_done` for a pending follow-up; marks done or schedules next run."""
        ts = now or _now()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM followups WHERE id = ? AND status = 'pending'", (followup_id,)
            ).fetchone()
            if row is None:
                return None
            item = _row(row)
            new_runs = item.runs_done + 1
            done = (not item.repeat) or new_runs >= item.max_runs
            next_status = "done" if done else "pending"
            next_run = item.next_run_at if done else ts + timedelta(seconds=item.delay_seconds)
            conn.execute(
                "UPDATE followups SET runs_done = ?, status = ?, next_run_at = ?, "
                "last_fired_at = ?, last_error = NULL, updated_at = ? "
                "WHERE id = ? AND status = 'pending' AND runs_done = ?",
                (new_runs, next_status, next_run.isoformat(), ts.isoformat(), ts.isoformat(), followup_id, item.runs_done),
            )
            updated = conn.execute("SELECT * FROM followups WHERE id = ?", (followup_id,)).fetchone()
        self._touched()
        return _row(updated) if updated else None

    def mark_failed(self, followup_id: str, error: str, *, now: datetime | None = None) -> bool:
        ts = now or _now()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE followups SET status = 'failed', last_error = ?, updated_at = ? "
                "WHERE id = ? AND status = 'pending'",
                (error[:500], ts.isoformat(), followup_id),
            )
            changed = cur.rowcount > 0
        if changed:
            self._touched()
        return changed

    def cancel(self, followup_id: str, *, session_id: str | None = None, reason: str | None = None) -> Followup:
        ts = _now()
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM followups WHERE id = ?", (followup_id,)).fetchone()
            if row is None:
                raise NotFound(f"no follow-up {followup_id!r}")
            item = _row(row)
            if session_id is not None and item.session_id != session_id:
                raise NotFound(f"no follow-up {followup_id!r}")
            if item.status == "pending":
                conn.execute(
                    "UPDATE followups SET status = 'cancelled', last_error = ?, updated_at = ? WHERE id = ?",
                    (reason, ts.isoformat(), followup_id),
                )
                item = _row(conn.execute("SELECT * FROM followups WHERE id = ?", (followup_id,)).fetchone())
        self._touched()
        return item

    def cancel_session(self, session_id: str, *, reason: str | None = None) -> list[Followup]:
        ts = _now()
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM followups WHERE session_id = ? AND status = 'pending'",
                (session_id,),
            ).fetchall()
            if not rows:
                return []
            conn.execute(
                "UPDATE followups SET status = 'cancelled', last_error = ?, updated_at = ? "
                "WHERE session_id = ? AND status = 'pending'",
                (reason, ts.isoformat(), session_id),
            )
            cancelled = [_row(r) for r in rows]
        self._touched()
        return cancelled

    def reaim(self, old_session_id: str, new_session_id: str) -> list[Followup]:
        ts = _now()
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM followups WHERE session_id = ? AND status = 'pending'",
                (old_session_id,),
            ).fetchall()
            if not rows:
                return []
            conn.execute(
                "UPDATE followups SET session_id = ?, updated_at = ? WHERE session_id = ? AND status = 'pending'",
                (new_session_id, ts.isoformat(), old_session_id),
            )
            moved = [
                _row(r)
                for r in conn.execute(
                    "SELECT * FROM followups WHERE session_id = ? AND status = 'pending'",
                    (new_session_id,),
                ).fetchall()
            ]
        self._touched()
        return moved
