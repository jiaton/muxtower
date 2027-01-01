"""When a timer goes off: by wall clock in its zone over both changes of the clocks, on a fixed grid, until its last
day; and where the zone comes from. Every time is given: nothing here reads the clock."""

from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from muxtower.triggers.clock import at_wall, first_known, next_time, passed, settled, system_zone
from muxtower.triggers.plans import Daily, Every, Once, When

NEW_YORK, BERLIN = ZoneInfo("America/New_York"), ZoneInfo("Europe/Berlin")
START = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)  # a Monday


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def walk(when: When, zone: ZoneInfo, after: datetime, n: int, last_day: date | None = None) -> list[str]:
    """The next `n` times, as the clock on the wall there shows them, with the offset."""
    found: list[str] = []
    at: datetime | None = after
    while len(found) < n and (at := next_time(when, zone, START, at, last_day)) is not None:
        found.append(at.astimezone(zone).strftime("%a %m-%d %H:%M %z"))
    return found


def test_nine_stays_nine_when_the_clocks_change() -> None:
    daily = Daily(time="09:00")
    assert walk(daily, NEW_YORK, utc("2027-03-13T00:00"), 3) == [
        "Sat 03-13 09:00 -0500", "Sun 03-14 09:00 -0400", "Mon 03-15 09:00 -0400",
    ]  # fmt: skip
    assert walk(daily, NEW_YORK, utc("2027-11-06T00:00"), 3) == [
        "Sat 11-06 09:00 -0400", "Sun 11-07 09:00 -0500", "Mon 11-08 09:00 -0500",
    ]  # fmt: skip


def test_an_hour_that_does_not_exist_runs_at_the_next_minute_that_does() -> None:
    assert walk(Daily(time="02:30"), NEW_YORK, utc("2027-03-13T00:00"), 3) == [
        "Sat 03-13 02:30 -0500", "Sun 03-14 03:00 -0400", "Mon 03-15 02:30 -0400",
    ]  # fmt: skip
    assert walk(Daily(time="02:30"), BERLIN, utc("2027-03-28T00:00"), 1) == ["Sun 03-28 03:00 +0200"]


def test_an_hour_that_comes_twice_runs_once_at_its_first() -> None:
    assert walk(Daily(time="01:30"), NEW_YORK, utc("2027-11-06T00:00"), 3) == [
        "Sat 11-06 01:30 -0400", "Sun 11-07 01:30 -0400", "Mon 11-08 01:30 -0500",
    ]  # fmt: skip


def test_a_day_the_zone_left_out_is_not_lost() -> None:
    apia = ZoneInfo("Pacific/Apia")  # it skipped 2011-12-30, a Friday
    assert walk(Daily(time="09:00", days=["fri"]), apia, utc("2011-12-24T00:00"), 2) == [
        "Sat 12-31 00:00 +1400", "Fri 01-06 09:00 +1400",
    ]  # fmt: skip


def test_only_on_its_days_and_in_the_zones_week() -> None:
    weekdays = Daily(time="09:00", days=["mon", "tue", "wed", "thu", "fri"])
    assert [t[:3] for t in walk(weekdays, BERLIN, START, 6)] == ["Tue", "Wed", "Thu", "Fri", "Mon", "Tue"]
    auckland = ZoneInfo("Pacific/Auckland")  # its Monday morning is Sunday in UTC
    assert walk(Daily(time="08:00", days=["mon"]), auckland, START, 1) == ["Mon 01-11 08:00 +1300"]
    evening = utc("2027-01-05T02:00")  # still Monday, 21:00, in New York
    assert walk(Daily(time="23:59", days=["mon"]), NEW_YORK, evening, 1) == ["Mon 01-04 23:59 -0500"]


def test_a_time_just_reached_is_not_given_again() -> None:
    nine = utc("2027-01-05T08:00")
    assert next_time(Daily(time="09:00"), BERLIN, START, nine, None) == nine + timedelta(days=1)
    assert next_time(Daily(time="09:00"), BERLIN, START, nine - timedelta(microseconds=1), None) == nine


def test_every_n_is_a_grid_from_its_start_that_a_late_look_does_not_move() -> None:
    every = Every(seconds=600)

    def after(minutes: float) -> float:
        found = next_time(every, BERLIN, START, START + timedelta(minutes=minutes), None)
        assert found is not None
        return (found - START).total_seconds() / 60

    assert [after(m) for m in (-5, 0, 3, 10, 27.5)] == [10, 10, 10, 20, 30]


def test_once_is_that_moment_or_the_wall_clock_there() -> None:
    def kept(at: str) -> datetime:
        when = settled(Once(at=datetime.fromisoformat(at)), NEW_YORK)
        assert isinstance(when, Once)
        return when.at

    assert kept("2027-01-04T16:20:00").isoformat() == "2027-01-04T16:20:00-05:00"
    assert kept("2027-01-04T22:20:00+01:00").isoformat() == "2027-01-04T16:20:00-05:00"
    assert kept("2027-03-14T02:30:00").isoformat() == "2027-03-14T03:00:00-04:00"
    assert kept("2027-11-07T01:30:00").isoformat() == "2027-11-07T01:30:00-04:00"
    once = Once(at=kept("2027-01-04T16:20:00"))
    assert next_time(once, NEW_YORK, START, START, None) == utc("2027-01-04T21:20")
    assert next_time(once, NEW_YORK, START, utc("2027-01-04T21:20"), None) is None


def test_its_last_day_is_whole_and_the_zones() -> None:
    last = date(2027, 1, 5)
    assert walk(Daily(time="23:59"), NEW_YORK, START, 9, last) == ["Mon 01-04 23:59 -0500", "Tue 01-05 23:59 -0500"]
    hourly = Every(seconds=3600)
    times = walk(hourly, NEW_YORK, START, 99, last)
    assert times[-1] == "Tue 01-05 23:00 -0500"
    found = passed(hourly, NEW_YORK, START, START, utc("2027-02-01T00:00"), last)
    assert found == (START + timedelta(hours=1), len(times))


@pytest.mark.parametrize("when", [Every(seconds=600), Daily(time="09:00"), Daily(time="01:30", days=["sun"])])
def test_the_times_passed_are_those_one_by_one(when: When) -> None:
    after, until = utc("2027-10-30T01:00"), utc("2027-11-09T01:00")
    at, one_by_one = next_time(when, NEW_YORK, START, after, None), []
    while at is not None and at <= until:
        one_by_one.append(at)
        at = next_time(when, NEW_YORK, START, at, None)
    assert passed(when, NEW_YORK, START, after, until, None) == (one_by_one[0], len(one_by_one))
    assert passed(when, NEW_YORK, START, after, one_by_one[0], None) == (one_by_one[0], 1)
    assert passed(when, NEW_YORK, START, after, one_by_one[0] - timedelta(seconds=1), None) is None


# --- where the zone comes from ----------------------------------------------------------------------------


def _etc(tmp_path: Path, link: str | None = None, text: str | None = None) -> Path:
    if link:
        (tmp_path / "localtime").symlink_to(link)
    if text:
        (tmp_path / "timezone").write_text(text)
    return tmp_path


@pytest.mark.parametrize(
    ("tz", "link", "text", "zone"),
    [
        (None, "/usr/share/zoneinfo/Europe/Berlin", None, "Europe/Berlin"),
        (None, "/var/db/timezone/zoneinfo/America/Argentina/Salta", None, "America/Argentina/Salta"),
        (None, None, "Asia/Tokyo\n", "Asia/Tokyo"),
        (None, "/somewhere/else", "Asia/Tokyo\n", "Asia/Tokyo"),
        (":America/New_York", "/usr/share/zoneinfo/Europe/Berlin", None, "America/New_York"),
        ("/usr/share/zoneinfo/Asia/Tokyo", None, None, "Asia/Tokyo"),
        ("FOO3BAR,M3.2.0,M11.1.0", "/usr/share/zoneinfo/Europe/Berlin", None, None),
        (None, None, None, None),
        (None, None, "Nowhere/Town", None),
    ],
)
def test_the_systems_zone_by_name(
    tmp_path: Path, tz: str | None, link: str | None, text: str | None, zone: str | None
) -> None:
    assert system_zone(lambda name: tz if name == "TZ" else None, _etc(tmp_path, link, text)) == zone


def test_the_first_known_zone_is_taken() -> None:
    assert first_known(["", None, "Nowhere/Town", "Europe/Berlin", "Asia/Tokyo"]) == "Europe/Berlin"
    assert first_known(["", None]) is None


def test_a_wall_clock_time_keeps_its_seconds() -> None:
    assert at_wall(date(2027, 1, 4), time(16, 20, 30), BERLIN) == utc("2027-01-04T15:20:30")
