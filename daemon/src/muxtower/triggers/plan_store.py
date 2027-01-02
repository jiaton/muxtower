"""Timers' plans as kept on the hub (`trigger_plans`): beside the trigger, never in its spec (migration 076).

A row with a word this daemon does not know (a newer one wrote it) is still a timer's: `PlanRow.when` is None, it never
runs, and nothing here writes over it but a new plan. Whoever decides by a plan reads it, decides and saves it in one
`transaction`."""

import json
import logging
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, Field

from muxtower.infra.db import Database
from muxtower.triggers.clock import known_zone
from muxtower.triggers.models import Action, DeliverAction, StartAction
from muxtower.triggers.plans import Daily, Ended, EndReason, Ends, Every, Fresh, Once, PausedBy, Plan, Tell, When
from muxtower.triggers.session_events import SessionEvents

logger = logging.getLogger("muxtower.triggers")

# What a plan goes by: the clock, or what sessions do. Whoever takes one tells the two apart.
Cause = When | SessionEvents

# Paused by itself for running so much without the owner: what its sessions do meanwhile is kept, and goes with the tap
# that lets it go on.
OURS = (PausedBy.ROUNDS, PausedBy.AWAY)


class Place(StrEnum):
    """Where its runs go, as its action says. In the plan too: a daemon from before new sessions is not to run one."""

    SESSION = "session"  # one that exists
    NEW = "new"  # a new session each time
    PUSH = "push"  # none: only a push


def place_of(action: Action) -> Place:
    if isinstance(action, DeliverAction):
        return Place.SESSION
    return Place.NEW if isinstance(action, StartAction) else Place.PUSH


# Whose a timer is, which decides what it may do. "asked": an agent proposed it, and it runs only once the owner has
# approved it, as it is then. "concierge": the concierge set it for another session, as the owner asked it to. Words of
# their own: a daemon from before runs no plan with one it does not know.
Whose = Literal["owner", "agent", "asked", "concierge"]
_WHOSE: tuple[Whose, ...] = get_args(Whose)


class _BySessions(SessionEvents):
    """How a plan that goes by what sessions do is kept: a fourth kind, which a daemon from before cannot read."""

    kind: Literal["session"] = "session"


class _Spec(BaseModel):
    when: Annotated[Once | Every | Daily | _BySessions, Field(discriminator="kind")]
    ends: Ends
    tell: Tell
    # Each kept only where it is not the plain one: a daemon from before runs no plan with a key it does not know, and
    # is to run the plain ones.
    fresh: Fresh = Fresh.OFF
    place: Place = Place.SESSION
    hold_back: bool = True

    def kept(self) -> str:
        return self.model_dump_json(exclude={k for k, plain in _PLAIN.items() if getattr(self, k) == plain})


_PLAIN = {"fresh": Fresh.OFF, "place": Place.SESSION, "hold_back": True}


def _as_kept(cause: Cause) -> Once | Every | Daily | _BySessions:
    return _BySessions(**cause.model_dump()) if isinstance(cause, SessionEvents) else cause


def _all_read(kept: Any, read: Any) -> bool:
    """Whether everything in the kept JSON is in what was read of it. A key a later version added would otherwise be
    left out unsaid, and the timer go off by half its plan."""
    if isinstance(kept, dict):
        return isinstance(read, dict) and all(k in read and _all_read(v, read[k]) for k, v in kept.items())
    return True


@dataclass(frozen=True)
class PlanRow:
    when: Cause | None  # None: not readable here
    zone: str
    ends: Ends
    tell: Tell
    whose: Whose
    start: datetime
    next_at: datetime | None
    runs: int = 0
    paused_by: PausedBy | None = None
    ended: Ended | None = None
    failures: int = 0  # failed runs in a row
    fresh: Fresh = Fresh.OFF
    place: Place = Place.SESSION
    hold_back: bool = True  # of one that goes by what sessions do (`nets.py`, `holds_back`)

    def asked_for(self) -> dict[str, Any] | None:
        """What an approval binds to beside the trigger's own; None for one that needs none."""
        if self.whose != "asked" or self.when is None:
            return None
        return {
            "when": _as_kept(self.when).model_dump(mode="json"), "zone": self.zone,
            "ends": self.ends.model_dump(mode="json"), "fresh": self.fresh.value,
        }  # fmt: skip

    def shown(self) -> Plan:
        by_events = self.when if isinstance(self.when, SessionEvents) else None
        when = None if isinstance(self.when, SessionEvents) else self.when
        return Plan(
            when=when, events=by_events, zone=self.zone, ends=self.ends, tell=self.tell, next_at=self.next_at,
            runs=self.runs, ended=self.ended, fresh=self.fresh, hold_back=self.hold_back,
        )  # fmt: skip


def stamp(at: datetime) -> str:
    """One text per moment, and in order as text: what the claim of a planned time and `next_at` go by."""
    return at.astimezone(UTC).isoformat(timespec="microseconds")


def moment(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


def _row(r: sqlite3.Row) -> PlanRow:
    """ValueError for one this daemon cannot read."""
    spec = _Spec.model_validate_json(r["spec"])
    if not _all_read(json.loads(r["spec"]), spec.model_dump(mode="json")):
        raise ValueError("an unknown key")
    if r["whose"] not in _WHOSE or known_zone(r["zone"]) is None:
        raise ValueError("an unknown word")
    ended_at = moment(r["ended_at"])
    cause: Cause = spec.when
    if isinstance(cause, _BySessions):
        cause = SessionEvents(**cause.model_dump(exclude={"kind"}))
    return PlanRow(
        when=cause, zone=r["zone"], ends=spec.ends, tell=spec.tell, whose=r["whose"],
        start=datetime.fromisoformat(r["start"]), next_at=moment(r["next_at"]), runs=r["runs"],
        paused_by=PausedBy(r["paused_by"]) if r["paused_by"] else None,
        ended=Ended(at=ended_at, why=EndReason(r["ended_why"])) if ended_at else None,
        failures=r["failures"], fresh=spec.fresh, place=spec.place, hold_back=spec.hold_back,
    )  # fmt: skip


class PlanStore:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._told: set[str] = set()  # those not readable, logged once each

    def _read(self, r: sqlite3.Row) -> PlanRow:
        try:
            return _row(r)
        except ValueError as exc:  # (pydantic's too) one row never costs the others
            if r["trigger_id"] not in self._told:
                self._told.add(r["trigger_id"])
                logger.warning("the plan of trigger %s cannot be read here (%s): it does not run",
                               r["trigger_id"], type(exc).__name__)  # fmt: skip
            whose: Whose = next((w for w in _WHOSE if w == r["whose"]), "owner")
            return PlanRow(None, r["zone"], Ends(), Tell.ALWAYS, whose, datetime.min.replace(tzinfo=UTC), None)

    def all(self) -> dict[str, PlanRow]:
        with self.db.connect() as conn:
            return {r["trigger_id"]: self._read(r) for r in conn.execute("SELECT * FROM trigger_plans")}

    def get(self, trigger_id: str) -> PlanRow | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM trigger_plans WHERE trigger_id = ?", (trigger_id,)).fetchone()
        return self._read(row) if row else None

    def save(self, trigger_id: str, plan: PlanRow) -> None:
        """The whole row: only inside the transaction `plan` was read in, or for a new one."""
        assert plan.when is not None, "a plan that cannot be read is never written back"
        spec = _Spec(
            when=_as_kept(plan.when),
            ends=plan.ends,
            tell=plan.tell,
            fresh=plan.fresh,
            place=plan.place,
            hold_back=plan.hold_back,
        ).kept()
        with self.db.connect() as conn:
            conn.execute(
                # never REPLACE: it would empty a column a later version adds
                "INSERT INTO trigger_plans (trigger_id, spec, zone, whose, start, next_at, runs, paused_by,"
                " ended_at, ended_why, failures) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (trigger_id)"
                " DO UPDATE SET"
                " spec = excluded.spec, zone = excluded.zone, whose = excluded.whose, start = excluded.start,"
                " next_at = excluded.next_at, runs = excluded.runs, paused_by = excluded.paused_by,"
                " ended_at = excluded.ended_at, ended_why = excluded.ended_why, failures = excluded.failures",
                (
                    trigger_id, spec, plan.zone, plan.whose, stamp(plan.start),
                    stamp(plan.next_at) if plan.next_at else None, plan.runs, plan.paused_by,
                    stamp(plan.ended.at) if plan.ended else None, plan.ended.why if plan.ended else None,
                    plan.failures,
                ),
            )  # fmt: skip

    def end(self, trigger_id: str, at: datetime, why: EndReason) -> None:
        with self.db.transaction() as conn:
            plan = self.get(trigger_id)
            if plan is not None and plan.when is not None and plan.ended is None:
                self.save(trigger_id, replace(plan, next_at=None, paused_by=None, ended=Ended(at=at, why=why)))
                # what its sessions did and no run took up
                conn.execute("DELETE FROM trigger_events WHERE trigger_id = ? AND run_id IS NULL", (trigger_id,))

    def pushed(self, trigger_id: str, at: datetime) -> None:
        with self.db.connect() as conn:
            conn.execute("UPDATE trigger_plans SET pushed_at = ? WHERE trigger_id = ?", (stamp(at), trigger_id))

    def pushed_at(self, trigger_id: str) -> datetime | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT pushed_at FROM trigger_plans WHERE trigger_id = ?", (trigger_id,)).fetchone()
        return moment(row["pushed_at"]) if row else None

    def delete(self, trigger_id: str) -> None:
        with self.db.connect() as conn:
            conn.execute("DELETE FROM trigger_plans WHERE trigger_id = ?", (trigger_id,))
