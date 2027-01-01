"""Whether an agent that hit its usage limit goes on by itself (`TurnError.wait`), from its own lines under its input
box (`runtimes/goes_on.py`); its hooks' word is taken in `failures.after_event`. Pure but for the clocks. It is a
part of the failed turn: what ends that, ends it."""

import time
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.goes_on import GoesOnSaid, Lines
from muxtower.runtimes.models import AgentState
from muxtower.sessions.failures import DRAWN_SECONDS, LIMIT_LIKE, FailedTurn

if TYPE_CHECKING:
    from muxtower.sessions.live import HookState

LOOKING_SECONDS = 10.0  # its screen not read for certain for this long: no wait is known of
GONE_SECONDS = 5.0  # its lines read as not there, and again this long after: cancelled
LOOKED_AT = ("looking", "waits", "stale")  # the words the hub acts on by its clock (`limit_rounds.py`)


def waits(failure: FailedTurn | None) -> bool:
    return failure is not None and failure.wait == "waits"


def monotonic() -> float:
    return time.monotonic()


def utc_now() -> datetime:
    return datetime.now(UTC)


def begins(failure: FailedTurn | None) -> FailedTurn | None:
    """A limit just told of, where its agent has such lines: they are looked for."""
    if failure is None or failure.kind != ErrorKind.USAGE_LIMIT or failure.wait is not None:
        return failure
    return replace(failure, wait="looking")


def unsettled(failure: FailedTurn | None) -> bool:
    """Its screen is to be read again though nothing on it moves."""
    return failure is not None and (failure.wait == "looking" or failure.gone_since is not None)


def looked(failure: FailedTurn | None, said: GoesOnSaid, hook: "HookState | None", working: bool) -> FailedTurn | None:
    """What a screen just read says. `working`: it shows its agent at work."""
    now = monotonic()
    if failure is None:
        drawn_before = hook is not None and hook.state == AgentState.BUSY and now - hook.at < DRAWN_SECONDS
        if said.lines is not Lines.THERE or working or drawn_before:
            return None
        failure = FailedTurn(ErrorKind.USAGE_LIMIT, now, source="screen", since=utc_now(), rule="goes-on")
    if failure.kind in LIMIT_LIKE and failure.kind != ErrorKind.USAGE_LIMIT and said.lines is Lines.THERE:
        failure = replace(failure, kind=ErrorKind.USAGE_LIMIT, resets_at=failure.resets_at or said.at)
    if failure.kind != ErrorKind.USAGE_LIMIT or failure.wait in ("stopped", "stale"):
        return failure
    if said.lines is Lines.THERE:
        until = said.at or failure.wait_until or failure.resets_at or utc_now()
        return replace(failure, wait="waits", wait_until=until, gone_since=None)
    if failure.wait == "looking":
        sure = said.lines is Lines.NOT_THERE and now - failure.at >= DRAWN_SECONDS
        return replace(failure, wait="none") if sure or now - failure.at >= LOOKING_SECONDS else failure
    if failure.wait != "waits":
        return failure
    if failure.wait_until is None or utc_now() >= failure.wait_until:
        return replace(failure, gone_since=None)  # it may be going on: the hub's ten minutes decide
    if said.lines is Lines.UNKNOWN:
        return failure
    if failure.gone_since is None:
        return replace(failure, gone_since=now)
    if now - failure.gone_since < GONE_SECONDS:
        return failure
    return replace(failure, wait="cancelled", wait_until=None, gone_since=None)
