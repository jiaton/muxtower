"""The rows of `resumes.py` in SQLite."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast, get_args

from muxtower.infra.db import Database

ResumeState = Literal["set", "typing", "typed", "not_known", "late"]


@dataclass(frozen=True)
class Resume:
    session_id: str
    name: str
    computer: str | None  # None: the hub's own machine
    failed_since: datetime
    resets_at: datetime
    due_at: datetime
    tapped_at: datetime
    state: ResumeState = "set"
    typed_at: datetime | None = None
    told: frozenset[str] = frozenset()
    away_at: datetime | None = None

    @property
    def at_once(self) -> bool:
        """To go as it was tapped, not at its limit's time: that one is always later than its tap."""
        return self.due_at == self.tapped_at


class ResumesStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def all(self) -> list[Resume]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM resumes ORDER BY session_id").fetchall()

        def at(value: str | None) -> datetime | None:
            return datetime.fromisoformat(value) if value else None

        return [
            Resume(
                session_id=r["session_id"],
                name=r["name"],
                computer=r["computer"],
                failed_since=datetime.fromisoformat(r["failed_since"]),
                resets_at=datetime.fromisoformat(r["resets_at"]),
                due_at=datetime.fromisoformat(r["due_at"]),
                tapped_at=datetime.fromisoformat(r["tapped_at"]),
                # A word not known here (a newer muxtower's): never one that types.
                state=cast(ResumeState, r["state"]) if r["state"] in get_args(ResumeState) else "not_known",
                typed_at=at(r["typed_at"]),
                told=frozenset(r["told"].split()),
                away_at=at(r["away_at"]),
            )
            for r in rows
        ]

    def write(self, changed: Iterable[Resume], gone: Iterable[str]) -> None:
        """All of it or none."""
        with self.db.transaction() as conn:
            conn.executemany("DELETE FROM resumes WHERE session_id = ?", [(sid,) for sid in gone])
            conn.executemany(
                "INSERT OR REPLACE INTO resumes"
                " (session_id, name, computer, failed_since, resets_at, due_at, state, tapped_at, typed_at, told,"
                " away_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        r.session_id,
                        r.name,
                        r.computer,
                        r.failed_since.isoformat(),
                        r.resets_at.isoformat(),
                        r.due_at.isoformat(),
                        r.state,
                        r.tapped_at.isoformat(),
                        r.typed_at.isoformat() if r.typed_at else None,
                        " ".join(sorted(r.told)),
                        r.away_at.isoformat() if r.away_at else None,
                    )
                    for r in changed
                ],
            )
