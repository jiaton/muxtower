"""A timer's plan: a trigger that goes off by the clock or by what sessions do (`session_events.py`), and its runs. Kept
apart from the trigger's own spec (an older daemon could not read a spec with a plan in it). What the API takes and
tells."""

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, Field, field_validator

from muxtower.triggers.session_events import SessionEvents, Told

CLOCK = r"^([01]\d|2[0-3]):[0-5]\d$"
SHOWN_RUNS = 50  # a page of a trigger's runs
MAX_RUNS_PAGE = 200


class Day(StrEnum):
    MON = "mon"
    TUE = "tue"
    WED = "wed"
    THU = "thu"
    FRI = "fri"
    SAT = "sat"
    SUN = "sun"


class Once(BaseModel):
    kind: Literal["once"] = "once"
    at: datetime = Field(
        description="without an offset (2027-01-04T16:20:00): that wall-clock time in the plan's zone; with one: "
        "that moment. Always told with its offset"
    )


class Every(BaseModel):
    """A fixed grid from when it was set: a run that came late does not move the ones after it."""

    kind: Literal["every"] = "every"
    seconds: int = Field(ge=1, le=366 * 86400)


class Daily(BaseModel):
    """At a wall-clock time in the plan's zone: 9:00 stays 9:00 when the clocks change."""

    kind: Literal["daily"] = "daily"
    time: str = Field(pattern=CLOCK, description='"09:00"')
    days: list[Day] = Field(default_factory=list, description="empty: every day")

    @field_validator("days")
    @classmethod
    def _in_order(cls, days: list[Day]) -> list[Day]:
        """Each once, Monday first; all seven are every day."""
        given = [d for d in Day if d in days]
        return [] if len(given) == len(Day) else given


When = Annotated[Once | Every | Daily, Field(discriminator="kind")]


class Ends(BaseModel):
    """When a repeating timer stops, whichever comes first; nothing set: never. One that goes off once ends with it."""

    when_done: bool = Field(default=False, description="once the agent says it is done")
    runs: int | None = Field(default=None, ge=1, le=1_000_000, description="after this many runs")
    on: date | None = Field(default=None, description="its last day, in the plan's zone")


class Tell(StrEnum):
    """Which of its runs push."""

    ALWAYS = "always"
    NEEDS = "needs"  # only one that failed or needs the owner


class Fresh(StrEnum):
    """Whether its session starts fresh before each run (an empty conversation, then its handover). Only an agent that
    can (`Capabilities.fresh_start`): for another, or where the clear fails, the run still goes in, and says so."""

    OFF = "off"
    QUIET = "quiet"  # once the owner has written nothing there for an hour
    ALWAYS = "always"  # as soon as it is idle


class NewPlan(BaseModel):
    """The owner's plan for a timer, made or changed, always whole. Changed: with the same `when`, its grid, its next
    time and its count of runs stay; with another, a new grid begins now. One that had ended starts anew either way,
    its count at 0. Its zone stays. Exactly one of `when` and `events` is given (else 400)."""

    when: When | None = Field(default=None, description="it goes off by the clock")
    events: SessionEvents | None = Field(
        default=None,
        description="it goes off by what sessions do. Refused (409) by a hub whose `Timers.level` is below 3. Always "
        "sent, null for the clock: a change that leaves it out, of a trigger that has them, is refused (409), as it "
        "comes from a page that cannot show them",
    )
    ends: Ends = Field(default_factory=Ends)
    tell: Tell = Tell.ALWAYS
    fresh: Fresh | None = Field(
        default=None,
        description="a fresh start first, into a session that exists. null or left out: as it is, off for a new one. "
        "Refused (409) by a hub whose `Timers.level` is below 2",
    )
    hold_back: bool | None = Field(
        default=None,
        description="of one with `events`: it pauses after 10 rounds in an hour and slows down after 50 runs in a day "
        "without the owner. null or left out: as it is, on for a new one. false: only the owner's own trigger, never "
        "one an agent made, also once it is the owner's (`Origin.session_id`): 409",
    )
    browser_zone: str | None = Field(
        default=None,
        description="the zone of the browser it is made in (IANA): used only where the hub knows no name for the "
        "owner's own (`Timers.zone`); a name the hub does not know counts as none. With no zone known at all: 400",
    )

    @field_validator("browser_zone")
    @classmethod
    def _known(cls, zone: str | None) -> str | None:
        try:
            return ZoneInfo(zone.strip()).key if zone and zone.strip() else None
        except (ValueError, OSError, KeyError):  # "Etc/Unknown": a browser says it
            return None


class EndReason(StrEnum):
    ONCE = "once"  # it was to go off once, and did
    DONE = "done"  # the agent said so
    RUNS = "runs"  # its number of runs
    DATE = "date"  # its last day is over
    # An agent's own: its session was archived. One with `events`: the last session it names was, or is gone.
    ARCHIVED = "archived"


class Ended(BaseModel):
    at: AwareDatetime
    why: EndReason


class Plan(BaseModel):
    """A timer's plan as it stands."""

    when: When | None = Field(
        description="null: it goes by `events`. Null, and no `events` either: this muxtower cannot read the plan (a "
        "newer one wrote it). The timer does not run and is told as paused, until it is given a plan or the newer one "
        "is back"
    )
    events: SessionEvents | None = Field(default=None, description="what sets it off, where that is not the clock")
    zone: str = Field(description="the zone its times are in, by name (IANA); kept when the owner's setting changes")
    ends: Ends
    tell: Tell
    fresh: Fresh = Field(default=Fresh.OFF, description="its session starts fresh before each run")
    hold_back: bool = Field(
        default=True, description="of one with `events`: it pauses and slows down where it runs a lot without the owner"
    )
    next_at: AwareDatetime | None = Field(
        default=None,
        description="when it goes off next; null: paused, ended, its one time has come, or it goes by `events`",
    )
    runs: int = Field(
        default=0, description="runs of this plan so far, as `ends.runs` counts them: without skipped ones and Run now"
    )
    ended: Ended | None = Field(default=None, description="it goes off no more; sent a plan again, it starts anew")


class PausedBy(StrEnum):
    OWNER = "owner"
    AGENT = "agent"  # the one that made it
    FAILURES = "failures"  # by itself, after three failed runs in a row
    ARCHIVED = "archived"  # its session was archived
    MODE = "mode"  # by itself: the permission mode of its new sessions is not there any more
    ROUNDS = "rounds"  # by itself: 10 times in an hour its own work came back to it, without the owner
    AWAY = "away"  # by itself: no sign of the owner for 14 days


class RunBy(StrEnum):
    PLAN = "plan"  # its time came
    NOW = "now"  # the owner's Run now
    EVENT = "event"  # a session did what it goes by (`told`)


class RunState(StrEnum):
    WAITING = "waiting"  # until its session is quiet and can be reached
    QUEUED = "queued"  # handed over: among the session's tasks
    TYPING = "typing"  # going in now
    GOING = "going"  # the agent works on it, or waits for the owner (the session says which)
    ENDED = "ended"  # `result` says how


class RunResult(StrEnum):
    NOTHING_NEW = "nothing_new"  # the agent said so
    FINISHED = "finished"
    FAILED = "failed"
    SKIPPED = "skipped"  # never went in
    NOT_KNOWN = "not_known"  # whether it went in, or how it ended, cannot be told


class RunReason(StrEnum):
    """Why a run waits, ran late, was skipped or failed."""

    PREVIOUS = "previous"  # the run before it was still waiting or going
    BUSY = "busy"  # its session was at work
    PROMPT = "prompt"  # its session waited for the owner
    DRAFT = "draft"  # text stood in its input box
    LIMIT = "limit"  # its usage limit; of a failed run: that is what its turn failed on
    OFFLINE = "offline"  # its machine was not connected
    HUB_OFF = "hub_off"  # muxtower was not running
    PAUSED = "paused"  # the trigger was paused while it waited
    ENDED = "ended"  # the trigger ended while it waited
    NO_SESSION = "no_session"  # its target meant no session
    NOT_QUIET = "not_quiet"  # a fresh start waits: the owner wrote in its session within the hour
    SESSIONS = "sessions"  # three sessions it started are at work or wait for the owner


# What a muxtower from before a fresh start first and new sessions cannot read (`nodes/protocol.py` PLACES_SINCE).
NEW_REASONS = frozenset({RunReason.NOT_QUIET, RunReason.SESSIONS})


class RunFresh(StrEnum):
    """What became of the fresh start before a run."""

    CLEARED = "cleared"
    FAILED = "failed"  # not cleared, or it cannot be told: the run went in all the same, and its message says so


class TriggerRun(BaseModel):
    """One time a timer went off."""

    id: int = Field(description="its place among the hub's runs: a later one is higher (`before`)")
    trigger_id: str
    name: str = Field(description="the trigger's name as the run's message says it (renamed since: the old one)")
    number: int | None = Field(
        default=None,
        description='as its message says it ("Run 7"); null: skipped, never numbered. Never given twice to one '
        "name, also when the trigger is deleted and made anew: `name` and `number` tell one run",
    )
    by: RunBy
    planned_at: AwareDatetime = Field(
        description="the time it was for; Run now: when it was pressed; an event: when it was taken up"
    )
    session_id: str | None = Field(
        default=None,
        description="the session it went to, or waits for; of a timer with new sessions: the one it started",
    )
    state: RunState
    result: RunResult | None = Field(default=None, description="once ended")
    handed_at: AwareDatetime | None = Field(
        default=None,
        description="when it was handed over to its session, before it was typed: its message in the conversation is "
        "never older. Only a push: when it was first tried, also while it is tried again. null: not handed over (yet)",
    )
    ended_at: AwareDatetime | None = None
    late: bool = Field(default=False, description="it went in well after its time (`reason`: why)")
    reason: RunReason | None = Field(default=None, description="why it waits, ran late, was skipped or failed")
    times: int = Field(default=1, ge=1, description="skipped: how many planned times in a row this one stands for")
    detail: str | None = Field(
        default=None, description="more in words: how it failed; skipped for `sessions`: their names"
    )
    fresh: RunFresh | None = Field(default=None, description="its fresh start, once tried; null: none, or not yet")
    stopped: Literal["round"] | None = Field(
        default=None,
        description="skipped, and why, where `reason` has no word for it. round: what would have set it off came "
        "straight of its own run, and it would go round again",
    )
    round: int | None = Field(
        default=None,
        description="its own work came back to it by way of an agent's message: which time within the hour this was, "
        "as it was handed over. null: it did not",
    )
    told: Told | None = Field(default=None, description="what set it off; null: no event did")


class RunNow(BaseModel):
    """What the owner has seen before a Run now."""

    owner_wrote_at: AwareDatetime | None = Field(
        default=None,
        description="of a 409 `owner_wrote`, exactly as it was told: start it fresh all the same. Written there again "
        "since, or a time the hub did not tell: 409 once more, with the time it is now",
    )


class Timers(BaseModel):
    """Whether this hub has timers, and the zone a new one's times are in."""

    available: bool = Field(description="false: this daemon is a node of a hub from before timers")
    zone: str | None = Field(
        default=None, description="the owner's zone by name (IANA); null: none known, a new plan takes `browser_zone`"
    )
    level: int = Field(
        default=1,
        description="what its timers can do. 1: into a session that exists. 2: also a fresh start first "
        "(`NewPlan.fresh`), a new session each time (a `start` action) and only a push (a `notify` action). 3: also "
        "set off by what sessions do (`NewPlan.events`)",
    )
