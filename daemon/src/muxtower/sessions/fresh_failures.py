"""A fresh start that failed (`fresh_start.py`): what is told of it, and, on a node, kept until its hub has it.

A node's link can be down when one fails, dead and not noticed yet, or not made yet after a restart. So a failure is
written down, in the transaction that ends its fresh start, and deleted once the hub has answered that it took it
(`nodes/session.py` asks, `nodes/failures.py` answers). Times go to the hub as seconds ago, worked out at each send:
the two machines' clocks need not agree."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import uuid4

from muxtower.infra.db import Database

logger = logging.getLogger("muxtower.fresh_start")

KEEP_FOR = timedelta(days=7)  # one no hub took by then is let go
WHY_CHARS = 300
LATE_SECONDS = 60.0  # told later than this, it says how long ago it was


@dataclass(frozen=True)
class Failed:
    """The payload of `fresh_start_failed:<session id>`."""

    why: str
    started: datetime | None = None  # when its clear was typed, by this daemon's clock; None: an older node's event
    failed: datetime | None = None
    requester_told: bool = False  # whoever asked for it was looked after already: only the owner is left to tell
    about: str | None = None  # what to call its session where this daemon does not list it

    def text(self, now: datetime) -> str:
        ago = _ago((now - self.failed).total_seconds()) if self.failed is not None else ""
        return self.why[: WHY_CHARS - len(ago)] + ago


def _ago(seconds: float) -> str:
    if seconds <= LATE_SECONDS:
        return ""
    for unit, size in (("d", 86_400), ("h", 3600)):
        if seconds >= size:
            return f" ({int(seconds // size)} {unit} ago)"
    return f" ({int(seconds // 60)} min ago)"


@dataclass(frozen=True)
class Kept:
    id: str
    session_id: str
    why: str
    typed_at: datetime
    failed_at: datetime

    def request(self, now: datetime) -> dict[str, object]:
        """What the hub is asked to take, as of now."""
        return {
            "id": self.id, "session_id": self.session_id, "why": self.why,
            "started_ago": max(0.0, (now - self.typed_at).total_seconds()),
            "failed_ago": max(0.0, (now - self.failed_at).total_seconds()),
        }  # fmt: skip


class FreshFailures:
    """Blocking. A node's failures its hub has not taken yet."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.keep_for = KEEP_FOR

    def add(self, session_id: str, why: str, typed_at: datetime, failed_at: datetime) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO fresh_failures (id, session_id, why, typed_at, failed_at) VALUES (?, ?, ?, ?, ?)",
                (uuid4().hex, session_id, why, typed_at.isoformat(), failed_at.isoformat()),
            )

    def waiting(self, now: datetime) -> list[Kept]:
        """The oldest first. One too old is let go."""
        with self.db.connect() as conn:
            rows = conn.execute("SELECT id, session_id, why, typed_at, failed_at FROM fresh_failures").fetchall()
        found = [Kept(r[0], r[1], r[2], datetime.fromisoformat(r[3]), datetime.fromisoformat(r[4])) for r in rows]
        kept = []
        for one in sorted(found, key=lambda kept: kept.failed_at):
            if now - one.failed_at > self.keep_for:
                logger.warning("session %s: its failed fresh start was never told to the hub: let go", one.session_id)
                self.delete(one.id)
            else:
                kept.append(one)
        return kept

    def has(self, failure_id: str) -> bool:
        with self.db.connect() as conn:
            return conn.execute("SELECT 1 FROM fresh_failures WHERE id = ?", (failure_id,)).fetchone() is not None

    def delete(self, failure_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM fresh_failures WHERE id = ?", (failure_id,))

    def clear(self) -> None:
        """They were for a hub this daemon is no longer a node of."""
        with self.db.connect() as conn:
            conn.execute("DELETE FROM fresh_failures")
