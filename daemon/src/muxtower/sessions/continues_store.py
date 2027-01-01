"""The rows of `limits_over.py` in SQLite."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from muxtower.infra.db import Database


@dataclass(frozen=True)
class Row:
    session_id: str
    name: str
    computer: str | None  # None: the hub's own machine
    failed_since: datetime
    until: datetime
    by: str = "agent"
    pushed_at: datetime | None = None
    away_at: datetime | None = None


class ContinuesStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def all(self) -> list[Row]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM continues ORDER BY session_id").fetchall()

        def at(value: str | None) -> datetime | None:
            return datetime.fromisoformat(value) if value else None

        return [
            Row(
                r["session_id"],
                r["name"],
                r["computer"],
                datetime.fromisoformat(r["failed_since"]),
                datetime.fromisoformat(r["until"]),
                r["by"],
                at(r["pushed_at"]),
                at(r["away_at"]),
            )
            for r in rows
        ]

    def write(self, changed: Iterable[Row], gone: Iterable[str]) -> None:
        """All of it or none."""
        with self.db.transaction() as conn:
            conn.executemany("DELETE FROM continues WHERE session_id = ?", [(sid,) for sid in gone])
            conn.executemany(
                "INSERT OR REPLACE INTO continues"
                " (session_id, name, computer, failed_since, until, by, pushed_at, away_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        r.session_id,
                        r.name,
                        r.computer,
                        r.failed_since.isoformat(),
                        r.until.isoformat(),
                        r.by,
                        r.pushed_at.isoformat() if r.pushed_at else None,
                        r.away_at.isoformat() if r.away_at else None,
                    )
                    for r in changed
                ],
            )
