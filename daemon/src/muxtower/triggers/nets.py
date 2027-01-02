"""What holds a trigger back that goes by what sessions do and runs a lot without the owner (`trigger_nets`).

It pauses where its own work came back to it ten times within an hour, and slows down after fifty runs in a day. Both
count from when the owner was last at it: they wrote where it goes or where it looks, or changed it, ran it or let it
go on. All of it is read from the database: a restart forgets nothing."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from muxtower.infra.db import Database
from muxtower.triggers.models import Trigger
from muxtower.triggers.plan_store import PlanRow, moment, stamp
from muxtower.triggers.plans import PausedBy
from muxtower.triggers.session_events import Slowed

ROUNDS = 10  # within an hour: the next one pauses it
SAY_FROM = 6  # the round from which on its message says so
HOUR, DAY = timedelta(hours=1), timedelta(hours=24)
SLOW_AFTER = 50  # runs within a day
HOURLY_AFTER = 100  # more, since it was slowed
AWAY = timedelta(days=14)
# The owner's mark may be this far ahead of a round's `now`: the round read it as it began, which can be seconds ago
# where it handed over to others first. Further ahead, the clock was put back since.
AHEAD = timedelta(minutes=5)


def holds_back(trigger: Trigger, plan: PlanRow) -> bool:
    """Whether the nets are asked at all. Only for a trigger the owner made can they be off."""
    return plan.hold_back or trigger.origin.session_id is not None


@dataclass(frozen=True)
class Stand:
    owner_at: datetime | None  # None: not known to have been at it
    slowed_since: datetime | None
    hourly_since: datetime | None

    @property
    def gap(self) -> int | None:
        return 3600 if self.hourly_since else 600 if self.slowed_since else None


class Nets:
    def __init__(self, db: Database) -> None:
        self.db = db

    def stand(self, trigger_id: str) -> Stand:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM trigger_nets WHERE trigger_id = ?", (trigger_id,)).fetchone()
        if row is None:
            return Stand(None, None, None)
        return Stand(moment(row["owner_at"]), moment(row["slowed_since"]), moment(row["hourly_since"]))

    def owner(self, trigger_id: str, at: datetime) -> None:
        """The owner is at it: full pace, and counted from now."""
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO trigger_nets (trigger_id, owner_at) VALUES (?, ?) ON CONFLICT (trigger_id)"
                " DO UPDATE SET owner_at = excluded.owner_at, slowed_since = NULL, hourly_since = NULL",
                (trigger_id, stamp(at)),
            )

    def wrote(self, trigger_id: str, sessions: Iterable[str]) -> bool:
        """The sessions it goes to or looks at, as they are now: whether the owner wrote in one and so took
        a slowing off. A session first listed says nothing of them: a loop may start new ones."""
        ids, latest = sorted(sessions), None
        with self.db.connect() as conn:
            for start in range(0, len(ids), 500):
                some = ids[start : start + 500]
                found = conn.execute(
                    "SELECT MAX(owner_at) AS at FROM session_causes"  # noqa: S608 - only marks are put in
                    f" WHERE session_id IN ({','.join('?' * len(some))})",
                    some,
                ).fetchone()["at"]
                latest = max(filter(None, (latest, found)), default=None)
        stand = self.stand(trigger_id)
        last = stand.owner_at
        if latest is None or (last is not None and latest <= stamp(last)):
            return False
        self.owner(trigger_id, datetime.fromisoformat(latest))
        return stand.gap is not None

    # --- counted ---------------------------------------------------------------------------------------

    def _handed(self, trigger_id: str, since: datetime | None, now: datetime, more: str = "") -> int:
        """Runs handed over after `since`, until now: a clock put back leaves some ahead of it."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM trigger_runs WHERE trigger_id = ? AND handed_at > ?"  # noqa: S608
                f" AND handed_at <= ?{more}",
                (trigger_id, stamp(since) if since else "", stamp(now)),
            ).fetchone()
        return int(row["n"])

    def _without_owner(self, trigger_id: str, within: timedelta, now: datetime) -> datetime:
        last = self.stand(trigger_id).owner_at
        return max(now - within, last) if last is not None and last <= now + AHEAD else now - within

    def rounds(self, trigger_id: str, now: datetime) -> int:
        """How often its own work came back to it within the hour, and set it off, without the owner."""
        since = self._without_owner(trigger_id, HOUR, now)
        return self._handed(trigger_id, since, now, " AND round > 0")

    def today(self, trigger_id: str, now: datetime) -> int:
        return self._handed(trigger_id, now - DAY, now)

    def handed(self, trigger_id: str, now: datetime) -> None:
        """A run was just handed over: whether it slows down from here on. It stays so until the owner is at it: by a
        day that moves on alone, one in ten minutes would never reach the hour, and be fast again by itself."""
        stand = self.stand(trigger_id)
        if stand.hourly_since is not None:
            return
        if stand.slowed_since is None:
            since, most, column = self._without_owner(trigger_id, DAY, now), SLOW_AFTER, "slowed_since"
        else:
            since, most, column = stand.slowed_since, HOURLY_AFTER, "hourly_since"
        if self._handed(trigger_id, since, now) >= most:
            with self.db.connect() as conn:
                conn.execute(
                    f"INSERT INTO trigger_nets (trigger_id, {column}) VALUES (?, ?)"  # noqa: S608 - one of two words
                    f" ON CONFLICT (trigger_id) DO UPDATE SET {column} = excluded.{column}",
                    (trigger_id, stamp(now)),
                )

    # --- what comes of it --------------------------------------------------------------------------------

    def next_from(self, trigger_id: str, now: datetime) -> datetime | None:
        """No run before this; None: now, also where its last run is later than that: the clock was put back, which
        must not stop it for as long."""
        gap = self.stand(trigger_id).gap
        if gap is None:
            return None
        with self.db.connect() as conn:
            last = conn.execute(
                "SELECT handed_at FROM trigger_runs WHERE trigger_id = ? AND handed_at IS NOT NULL"
                " ORDER BY id DESC LIMIT 1",
                (trigger_id,),
            ).fetchone()
        before = moment(last["handed_at"]) if last is not None else None
        if before is None or before > now:
            return None
        at = before + timedelta(seconds=gap)
        return at if at > now else None

    def pauses(self, trigger_id: str, plan: PlanRow, came_round: bool, now: datetime) -> tuple[PausedBy, str] | None:
        """Why it does not go off but pauses, and how its owner is told."""
        if came_round and self.rounds(trigger_id, now) >= ROUNDS:
            return PausedBy.ROUNDS, f"{ROUNDS} rounds in an hour without you"
        hourly = self.stand(trigger_id).hourly_since
        if hourly is not None and now - hourly >= AWAY:
            return PausedBy.AWAY, f"{AWAY.days} days at one run an hour without you"
        if now - (self._anywhere() or plan.start) >= AWAY:
            return PausedBy.AWAY, f"no sign of you for {AWAY.days} days"
        return None

    def _anywhere(self) -> datetime | None:
        """The last sign of the owner, in any session or at any trigger."""
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT MAX(at) AS at FROM (SELECT MAX(owner_at) AS at FROM session_causes"
                " UNION ALL SELECT MAX(owner_at) FROM trigger_nets)"
            ).fetchone()
        return moment(row["at"])

    def shown(self, trigger_id: str, now: datetime) -> Slowed | None:
        stand = self.stand(trigger_id)
        if stand.gap is None:
            return None
        runs = self._handed(trigger_id, stand.owner_at, now)
        return Slowed(gap=3600 if stand.hourly_since else 600, runs=runs, next_from=self.next_from(trigger_id, now))
