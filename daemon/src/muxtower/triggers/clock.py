"""When a timer goes off (pure, but for `system_zone`): wall-clock times in the plan's zone, kept by its name, so
that 9:00 stays 9:00 when the clocks change."""

import os
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from muxtower.triggers.plans import Daily, Day, Every, Once, When

MINUTE = timedelta(minutes=1)
DAYS_AHEAD = 9  # a weekday comes within 7 days; a day the zone left out altogether may push it on


def known_zone(name: str | None) -> str | None:
    """`name` when it is a zone's."""
    try:
        return ZoneInfo(name.strip()).key if name and name.strip() else None
    except (ValueError, OSError, KeyError):
        return None


def system_zone(environ: Callable[[str], str | None] = os.environ.get, etc: Path = Path("/etc")) -> str | None:
    """This machine's zone by name: TZ, what /etc/localtime points at (Linux, macOS), /etc/timezone. None: it has no
    name for it, only today's offset, which the next change of the clocks makes wrong."""
    given = environ("TZ")
    if given:  # it is what the machine goes by: one without a name ("EST5EDT,M3…") is not overruled by another
        return known_zone(given.removeprefix(":").rpartition("zoneinfo/")[2])
    try:
        _, found, name = str((etc / "localtime").readlink()).rpartition("zoneinfo/")
        if found and (zone := known_zone(name)):
            return zone
    except OSError:
        pass
    try:
        return known_zone((etc / "timezone").read_text())
    except (OSError, UnicodeDecodeError):
        return None


# What a machine, most often a container, says where nobody set a zone. Not places that keep the same time all year.
_UTC_NAMES = frozenset(
    prefix + name
    for prefix in ("", "Etc/")
    for name in ("UTC", "UCT", "Zulu", "Universal", "Greenwich", "GMT", "GMT0", "GMT+0", "GMT-0")
)


def owners_zone(setting: str | None, system: str | None) -> str | None:
    """The owner's zone as the hub knows it: the setting, whatever it says; else this machine's, unless that only
    says UTC (then the browser knows better)."""
    if zone := known_zone(setting):
        return zone
    zone = known_zone(system)
    return None if zone in _UTC_NAMES else zone


def first_known(names: Iterable[str | None]) -> str | None:
    return next((zone for name in names if (zone := known_zone(name))), None)


def at_wall(day: date, clock: time, zone: ZoneInfo) -> datetime:
    """That wall-clock time there, in UTC: a time that comes twice is its first; one the clocks jump over is the next
    minute that exists."""
    wall = datetime.combine(day, clock)
    while True:
        found = wall.replace(tzinfo=zone).astimezone(UTC)
        if found.astimezone(zone).replace(tzinfo=None, fold=0) == wall:
            return found
        wall = wall.replace(second=0, microsecond=0) + MINUTE


def settled(when: When, zone: ZoneInfo) -> When:
    """`when` as it is kept: a single time without an offset read in the zone, and told with its offset there."""
    if not isinstance(when, Once):
        return when
    at = when.at if when.at.tzinfo is not None else at_wall(when.at.date(), when.at.time(), zone)
    return Once(at=at.astimezone(zone))


def next_time(when: When, zone: ZoneInfo, start: datetime, after: datetime, last_day: date | None) -> datetime | None:
    """The first time after `after`, in UTC; None: none comes any more. `start`: where the grid of "every N" begins
    (its first time is one N later). `last_day`: the last in the zone it may fall on."""
    if isinstance(when, Once):
        found = when.at.astimezone(UTC) if when.at > after else None
    elif isinstance(when, Every):
        step = timedelta(seconds=when.seconds)
        passed = max(0, (after - start) // step)
        found = start.astimezone(UTC) + step * (passed + 1)
    else:
        found = _next_daily(when, zone, after)
    if found is None or (last_day is not None and found.astimezone(zone).date() > last_day):
        return None
    return found


def _next_daily(when: Daily, zone: ZoneInfo, after: datetime) -> datetime | None:
    today, clock = after.astimezone(zone).date(), time.fromisoformat(when.time)
    days = {list(Day).index(d) for d in when.days} or set(range(7))
    for ahead in range(DAYS_AHEAD):
        day = today + timedelta(days=ahead)
        if day.weekday() in days and (found := at_wall(day, clock, zone)) > after:
            return found
    return None


def passed(
    when: When, zone: ZoneInfo, start: datetime, after: datetime, until: datetime, last_day: date | None
) -> tuple[datetime, int] | None:
    """The times after `after` up to `until`, as the first and how many; None: none."""
    first = next_time(when, zone, start, after, last_day)
    if first is None or first > until:
        return None
    if isinstance(when, Every):  # counted, not walked: every 30 seconds over a month off is 86,400
        step = timedelta(seconds=when.seconds)
        over = at_wall(last_day + timedelta(days=1), time(), zone) if last_day else None
        end = until if over is None else min(until, over - timedelta(microseconds=1))
        return first, (end - first) // step + 1
    count = 0
    at: datetime | None = first
    while at is not None and at <= until:
        count, at = count + 1, next_time(when, zone, start, at, last_day)
    return first, count
