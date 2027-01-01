"""Timers' plans as kept on the hub (`trigger_plans`): beside the trigger, never in its spec (migration 076)."""

import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel

from muxtower.infra.db import Database
from muxtower.triggers.plans import Ended, EndReason, Ends, PausedBy, Plan, Tell, When


class _Spec(BaseModel):
    when: When
    ends: Ends
    tell: Tell


@dataclass(frozen=True)
class PlanRow:
    when: When
    zone: str
    ends: Ends
    tell: Tell
    whose: Literal["owner", "agent"]
    start: datetime
    next_at: datetime | None
    runs: int = 0
    paused_by: PausedBy | None = None
    ended: Ended | None = None

    def shown(self) -> Plan:
        return Plan(
            when=self.when, zone=self.zone, ends=self.ends, tell=self.tell, next_at=self.next_at, runs=self.runs,
            ended=self.ended,
        )  # fmt: skip


def stamp(at: datetime) -> str:
    """One text per moment, and in order as text: what the claim of a planned time and `next_at` go by."""
    return at.astimezone(UTC).isoformat(timespec="microseconds")


def moment(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def _row(r: sqlite3.Row) -> PlanRow:
    spec = _Spec.model_validate(json.loads(r["spec"]))
    ended_at = moment(r["ended_at"])
    start = moment(r["start"])
    assert start is not None
    return PlanRow(
        when=spec.when, zone=r["zone"], ends=spec.ends, tell=spec.tell, whose=r["whose"], start=start,
        next_at=moment(r["next_at"]), runs=r["runs"], paused_by=PausedBy(r["paused_by"]) if r["paused_by"] else None,
        ended=Ended(at=ended_at, why=EndReason(r["ended_why"])) if ended_at else None,
    )  # fmt: skip


class PlanStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def all(self) -> dict[str, PlanRow]:
        with self.db.connect() as conn:
            return {r["trigger_id"]: _row(r) for r in conn.execute("SELECT * FROM trigger_plans")}

    def get(self, trigger_id: str) -> PlanRow | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM trigger_plans WHERE trigger_id = ?", (trigger_id,)).fetchone()
        return _row(row) if row else None

    def save(self, trigger_id: str, plan: PlanRow) -> None:
        spec = _Spec(when=plan.when, ends=plan.ends, tell=plan.tell).model_dump_json()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO trigger_plans (trigger_id, spec, zone, whose, start, next_at, runs, paused_by,"
                " ended_at, ended_why) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    trigger_id, spec, plan.zone, plan.whose, stamp(plan.start),
                    stamp(plan.next_at) if plan.next_at else None, plan.runs, plan.paused_by,
                    stamp(plan.ended.at) if plan.ended else None, plan.ended.why if plan.ended else None,
                ),
            )  # fmt: skip

    def end(self, trigger_id: str, at: datetime, why: EndReason) -> None:
        if (plan := self.get(trigger_id)) is not None and plan.ended is None:
            self.save(trigger_id, replace(plan, next_at=None, paused_by=None, ended=Ended(at=at, why=why)))

    def delete(self, trigger_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM trigger_plans WHERE trigger_id = ?", (trigger_id,))
