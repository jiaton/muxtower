"""A computer's word on an agent that waits out its usage limit: read under its input box, from its own hooks, and kept
(`runtimes/goes_on.py`, `sessions/limit_waits.py`). Made-up data only."""

import json
import logging
import time
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict
from muxtower.hooks.events import HookEvent
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.goes_on import Lines
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.failures import FailedTurn, TurnMark, after_event, after_mark
from muxtower.sessions.limit_waits import unsettled
from muxtower.sessions.limits_over import continues_of
from muxtower.sessions.live import LiveSession
from muxtower.sessions.models import TurnError
from muxtower.terminal.models import SendInput
from tests import screens
from tests.fakes import FakeTmux
from tests.test_fresh_start import Clock, _hook, _launch
from tests.test_panels import PANELS

CLAUDE = load_runtimes(None)["claude-code"]
RULE = "─" * 60
SINCE = datetime(2027, 1, 4, 13, 5).astimezone()
AT = datetime(2027, 1, 4, 15, 45).astimezone()
LINES = "  Usage limit reached · limit resets 3:45pm\n  Continuing automatically at 3:45pm · esc to cancel"
SHORTLY = "  Usage limit reached\n  Continuing shortly"
MODES = "  ⏵⏵ bypass permissions on (shift+tab to cycle)"


def box(under: str = "", above: str = "● Done.", typed: str = "") -> str:
    return "\n".join(part for part in (above, "", RULE, f"❯ {typed}", RULE, under, MODES) if part)


# --- the lines ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("under", "at"),
    [
        (LINES, AT),
        (SHORTLY, None),
        ("  Continuing automatically at 3pm · esc to cancel", AT.replace(minute=0)),
        ("  Continuing automatically at Jan 8, 10:30am · esc to cancel", datetime(2027, 1, 8, 10, 30).astimezone()),
        ("  Continuing automatically at 1:02am", datetime(2027, 1, 5, 1, 2).astimezone()),  # the next day's
        ("  Usage limit reached · Continuing automatically at 3:45pm", AT),
        ("  Continuing automatically\n  at 3:45pm", AT),  # wrapped by a narrow pane
        ("  Continuing automatically at a time it writes another way", None),  # it waits all the same
    ],
)
def test_the_lines_are_read_under_its_input_box(under: str, at: datetime | None) -> None:
    found = CLAUDE.goes_on(box(under), SINCE)
    assert (found.lines, found.at) == (Lines.THERE, at)


@pytest.mark.parametrize(
    "screen",
    [
        box(),
        box(above=f"● It says:\n{LINES}"),  # a reply, a file shown, a teammate's message
        box(typed="Continuing automatically at 3:45pm"),  # a draft
        box("  Not Continuing automatically at 3:45pm"),
    ],
)
def test_the_same_words_elsewhere_are_no_wait(screen: str) -> None:
    assert CLAUDE.goes_on(screen, SINCE).lines is Lines.NOT_THERE


@pytest.mark.parametrize("screen", ["", LINES, f"● A view without a box\n{LINES}", screens.PERMISSION])
def test_without_its_input_box_nothing_is_known(screen: str) -> None:
    assert CLAUDE.goes_on(screen, SINCE).lines is Lines.UNKNOWN


def test_a_time_is_placed_from_the_failure_not_from_the_look() -> None:
    """Else one that still stands an hour late would be read as tomorrow's, and quiet for a day more."""
    late = datetime(2027, 1, 4, 23, 50).astimezone()
    assert CLAUDE.goes_on(box("  Continuing automatically at 12:10am"), late).at == late + timedelta(minutes=20)


def test_an_agent_without_such_lines_has_no_rule_for_them() -> None:
    assert [name for name, r in load_runtimes(None).items() if r.reads_goes_on] == ["claude-code"]


def test_a_bad_rule_goes_alone(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    (tmp_path / "claude-code.toml").write_text('name = "claude-code"\n[errors.goes_on]\npattern = "("\n')
    with caplog.at_level(logging.ERROR, "muxtower.runtimes"):
        runtime = load_runtimes(tmp_path)["claude-code"]
    assert runtime.errors.read("rate_limit", "You've hit your limit · resets 3pm").kind is ErrorKind.USAGE_LIMIT
    assert caplog.records


# --- what is made of them, through its real hooks and screens ------------------------------------------------


class Limited:
    """A launched session whose daemon's clock goes on by hand."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app, self.ahead = app, 0.0
        self.sid, self.pane, self.headers = _launch(app, tmux, folder, Clock())
        from muxtower.sessions import limit_waits

        mono, wall = limit_waits.monotonic, limit_waits.utc_now
        monkeypatch.setattr(limit_waits, "monotonic", lambda: mono() + self.ahead)
        monkeypatch.setattr(limit_waits, "utc_now", lambda: wall() + timedelta(seconds=self.ahead))

    def hook(self, name: str, **fields: object) -> None:
        _hook(self.app, self.headers, hook_event_name=name, **fields)

    def says(self, kind: str) -> None:
        self.hook("Notification", notification_type=kind, message="made up")

    def fails(self, text: str = "You've hit your limit") -> None:
        self.hook("StopFailure", error="rate_limit", last_assistant_message=text)

    def shows(self, screen: str) -> None:
        self.pane.screen = screen
        self.app.state.monitor.tick()

    def passes(self, seconds: float) -> None:
        """Time goes by on a screen that does not change."""
        self.ahead += seconds
        self.app.state.monitor.tick()

    @property
    def live(self) -> LiveSession:
        live: LiveSession = self.app.state.sessions.live_of(self.sid)
        return live

    @property
    def error(self) -> TurnError | None:
        pending = self.app.state.sessions.get(self.sid).pending
        return pending.error if pending else None

    @property
    def wait(self) -> str | None:
        return self.error.wait if self.error else None

    @property
    def until(self) -> datetime | None:
        return self.error.wait_until if self.error else None


@pytest.fixture
def one(app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Limited:
    return Limited(app, tmux, tmp_path, monkeypatch)


def soon(hours: float = 2) -> tuple[str, datetime]:
    """A time as the lines say it, and what it means."""
    at = (datetime.now().astimezone() + timedelta(hours=hours)).replace(second=0, microsecond=0)
    return at.strftime("%I:%M%p").lstrip("0").lower(), at


def waiting(said: str) -> str:
    return box(f"  Usage limit reached · limit resets {said}\n  Continuing automatically at {said} · esc to cancel")


def test_it_looks_then_waits_for_the_time_the_lines_say(one: Limited) -> None:
    one.fails()
    assert (one.wait, one.until) == ("looking", None)
    said, at = soon()
    one.shows(waiting(said))
    assert (one.wait, one.until) == ("waits", at)


def test_no_lines_read_for_certain_is_none(one: Limited) -> None:
    one.fails()
    one.shows(box())
    assert one.wait == "looking"  # drawn before it failed, perhaps
    one.passes(3)
    assert (one.wait, one.until) == ("none", None)


def test_a_screen_that_cannot_be_read_is_none_after_ten_seconds(one: Limited) -> None:
    one.fails()
    one.shows("● A view without a box")
    one.passes(9)
    assert one.wait == "looking"
    one.passes(2)
    assert one.wait == "none"


def test_lines_that_come_late_count_all_the_same(one: Limited) -> None:
    one.fails()
    one.shows(box())
    one.passes(12)
    assert one.wait == "none"
    one.shows(waiting(soon()[0]))
    assert one.wait == "waits"


def test_the_lines_alone_are_a_limit(one: Limited) -> None:
    """It is not known whether its hook tells of the failure as the wait begins."""
    said, at = soon()
    one.shows(waiting(said))
    assert one.error is not None and one.error.kind is ErrorKind.USAGE_LIMIT
    assert (one.wait, one.until) == ("waits", at)


def test_a_turn_that_ran_into_it_with_no_word_of_its_hook(one: Limited) -> None:
    """A prompt, some seconds, and then the lines: no StopFailure came."""
    one.hook("UserPromptSubmit", prompt="go on")
    one.passes(3)
    assert one.error is None
    said, at = soon()
    one.shows(waiting(said))
    shown = one.app.state.sessions.get(one.sid)
    assert shown.state is AgentState.ERROR and one.error is not None
    assert (one.error.kind, one.wait, one.until) == (ErrorKind.USAGE_LIMIT, "waits", at)


def test_lines_drawn_before_a_turn_that_just_began_are_none(one: Limited) -> None:
    one.hook("UserPromptSubmit", prompt="go on")
    one.shows(waiting(soon()[0]))
    assert one.error is None


# --- when it goes on, where its lines name no time -----------------------------------------------------------


def test_shortly_keeps_the_time_read_before(one: Limited) -> None:
    said, at = soon()
    one.shows(waiting(said))
    one.shows(box(SHORTLY))
    assert (one.wait, one.until) == ("waits", at)


def test_shortly_alone_takes_the_limits_reset(one: Limited) -> None:
    said, at = soon()
    one.fails(f"You've hit your limit · resets {said}")
    one.shows(box(SHORTLY))
    assert (one.wait, one.until) == ("waits", at)


def test_shortly_with_no_time_known_is_from_when_it_was_first_read(one: Limited) -> None:
    one.fails()
    one.shows(box(SHORTLY))
    first = one.until
    assert one.wait == "waits" and first is not None and first.tzinfo is not None
    one.ahead += 300
    one.shows(box(SHORTLY + "\n"))
    one.shows(box(SHORTLY, above="● Drawn again."))
    assert one.until == first  # it does not move with each look


# --- how it ends ----------------------------------------------------------------------------------------------


def test_cancelled_only_when_read_twice_five_seconds_apart(one: Limited) -> None:
    one.shows(waiting(soon()[0]))
    one.shows(box())
    one.passes(4)
    assert one.wait == "waits"
    one.passes(2)
    assert (one.wait, one.until) == ("cancelled", None)


@pytest.mark.parametrize("between", ["● A view without a box", screens.PERMISSION])
def test_a_dialog_or_a_screen_without_its_box_cancels_nothing(one: Limited, between: str) -> None:
    said, at = soon()
    one.shows(waiting(said))
    one.shows(between)
    one.passes(60)
    one.shows(waiting(said))
    assert (one.wait, one.until) == ("waits", at)


@pytest.mark.parametrize("panel", PANELS)
def test_its_own_panel_over_it_hides_nothing(one: Limited, panel: str) -> None:
    """It asks nothing: the failure shows through it as it is, and the hub's word goes on."""
    said, at = soon()
    one.shows(waiting(said))
    one.shows(panel)
    one.passes(60)
    shown = one.app.state.sessions.get(one.sid)
    found = continues_of(shown, datetime.now(UTC))
    assert shown.state is AgentState.ERROR and (one.wait, one.until) == ("waits", at)
    assert found is not None and found.state == "waits"


def test_lines_back_after_a_moment_were_never_gone(one: Limited) -> None:
    said, _ = soon()
    one.shows(waiting(said))
    one.shows(box())
    one.shows(waiting(said))
    one.ahead += 60
    one.shows(box())
    assert one.wait == "waits"  # the five seconds count anew


def test_after_its_time_lines_that_go_say_nothing(one: Limited) -> None:
    said, at = soon()
    one.shows(waiting(said))
    one.ahead += 2 * 3600 + 60
    one.shows(box())
    one.passes(60)
    assert (one.wait, one.until) == ("waits", at)


def test_its_hooks_say_that_it_will_not_or_could_not(one: Limited) -> None:
    said, at = soon()
    one.shows(waiting(said))
    one.says("quota_auto_resume_fired")
    assert one.wait == "waits"  # it only says that it tries
    one.says("quota_auto_resume_stale")
    assert (one.wait, one.until) == ("stale", at)
    one.shows(waiting(said) + "\n")
    assert one.wait == "stale"  # its lines may stand a moment longer
    one.says("quota_auto_resume_disabled")
    assert (one.wait, one.until) == ("stopped", None)


def test_stale_without_a_time_read_has_one_all_the_same(one: Limited) -> None:
    one.fails()
    one.says("quota_auto_resume_stale")
    assert one.wait == "stale" and one.until is not None and one.until.tzinfo is not None


def test_its_hooks_say_nothing_of_another_failure(one: Limited) -> None:
    one.hook("StopFailure", error="server_error", last_assistant_message="API Error: Overloaded")
    one.says("quota_auto_resume_disabled")
    one.shows(box())
    one.passes(60)
    assert one.error is not None and one.wait is None


def test_a_turn_ends_it_and_a_new_limit_is_read_anew(one: Limited) -> None:
    one.shows(waiting(soon()[0]))
    one.hook("UserPromptSubmit", prompt="go on")
    assert one.error is None
    one.fails()
    assert (one.wait, one.until) == ("looking", None)
    said, at = soon(7)
    one.shows(waiting(said))
    assert (one.wait, one.until) == ("waits", at)


# --- a failure told as another kind --------------------------------------------------------------------------


@pytest.mark.parametrize("told", ["API Error: Rate limit reached", "Some words of a later version"])
@pytest.mark.parametrize("code", ["rate_limit", "a_later_code"])
def test_the_lines_make_it_a_usage_limit_and_the_same_failure(one: Limited, told: str, code: str) -> None:
    one.hook("StopFailure", error=code, last_assistant_message=told)
    before = one.live.failure
    assert before is not None and before.kind in (ErrorKind.RATE_LIMITED, ErrorKind.UNKNOWN) and one.wait is None
    said, at = soon()
    one.shows(waiting(said))
    after = one.live.failure
    assert after is not None and (after.kind, after.wait, after.wait_until) == (ErrorKind.USAGE_LIMIT, "waits", at)
    assert (after.since, after.prompt, after.text) == (before.since, before.prompt, before.text)
    assert after.resets_at == at


def test_until_the_lines_are_read_such_a_one_is_as_ever(one: Limited) -> None:
    one.hook("StopFailure", error="rate_limit", last_assistant_message="API Error: Rate limit reached")
    for _ in range(3):
        one.shows(box(above=f"● It says:\n{LINES}"))  # quoted in a reply
        one.passes(6)
        assert one.error is not None and (one.error.kind, one.wait) == (ErrorKind.RATE_LIMITED, None)


@pytest.mark.parametrize(
    ("code", "kind"),
    [
        ("authentication_failed", ErrorKind.LOGIN_REQUIRED),
        ("billing_error", ErrorKind.SUBSCRIPTION),
        ("server_error", ErrorKind.CONNECTION),
    ],
)
def test_no_other_kind_becomes_one(one: Limited, code: str, kind: ErrorKind) -> None:
    one.hook("StopFailure", error=code, last_assistant_message="made up")
    one.shows(waiting(soon()[0]))
    assert one.error is not None and (one.error.kind, one.wait) == (kind, None)


def test_told_again_by_its_hook_it_neither_turns_back_nor_loses_its_wait(one: Limited) -> None:
    said, at = soon()
    one.shows(waiting(said))  # the lines came first
    since = one.live.failure.since if one.live.failure else None
    one.hook("StopFailure", error="rate_limit", last_assistant_message="API Error: Rate limit reached")
    assert one.error is not None and one.error.kind is ErrorKind.USAGE_LIMIT
    assert (one.wait, one.until, one.error.since) == ("waits", at, since)


def test_told_again_by_its_transcript_it_stays_as_it_is() -> None:
    errors = CLAUDE.errors
    now = time.monotonic()
    stands = FailedTurn(ErrorKind.USAGE_LIMIT, now, source="screen", wait="waits", wait_until=AT)
    mark = TurnMark(time.time() - 1, ended=True, failed=True, text="API Error: Rate limit reached", code="rate_limit")
    found = after_mark(stands, mark, None, errors, now)
    assert found is not None and (found.kind, found.wait, found.wait_until) == (ErrorKind.USAGE_LIMIT, "waits", AT)
    assert (found.since, found.source) == (stands.since, "transcript")


def test_a_failure_of_another_kind_or_of_a_later_turn_is_a_new_one() -> None:
    now = time.monotonic()
    stands = FailedTurn(ErrorKind.USAGE_LIMIT, now - 300, source="screen", wait="waits", wait_until=AT)
    late = HookEvent(hook_event_name="StopFailure", error="rate_limit")  # type: ignore[call-arg]
    found = after_event(stands, late, CLAUDE.errors, now)
    assert found is not None and (found.kind, found.wait) == (ErrorKind.RATE_LIMITED, None)
    other = HookEvent(hook_event_name="StopFailure", error="authentication_failed")  # type: ignore[call-arg]
    found = after_event(replace(stands, at=now), other, CLAUDE.errors, now)
    assert found is not None and (found.kind, found.wait) == (ErrorKind.LOGIN_REQUIRED, None)


# --- a narrow pane, and looking that ends ----------------------------------------------------------------------


def test_a_wrapped_footer_reads_as_a_dialog_and_is_read_rightly_once_wide_again(one: Limited) -> None:
    """Left so: the side to fail on is the loud one."""
    said, at = soon()
    wrapped = box(f"  Continuing automatically at {said} ·\n  esc to cancel")
    assert CLAUDE.goes_on(wrapped, SINCE).lines is Lines.UNKNOWN
    one.fails()
    one.shows(wrapped)
    one.passes(12)
    shown = one.app.state.sessions.get(one.sid)
    assert shown.needs_attention and shown.state in APPROVABLE_STATES and not CLAUDE.composer_empty(wrapped)
    assert one.live.failure is not None and one.live.failure.wait == "none"
    typed = list(one.pane.sent)
    with suppress(Conflict):  # refused or held: either way nothing goes in
        message = SendInput(text="Look at the tests", enter=True, after_error=True)
        assert one.app.state.directory.send_if_no_dialog(one.sid, message) is False
    assert one.pane.sent == typed
    one.shows(waiting(said))
    assert (one.wait, one.until) == ("waits", at)


def test_a_pane_on_which_nothing_moves_is_read_again_while_it_looks(one: Limited) -> None:
    """The monitor skips a quiet pane, and these seconds are to be kept all the same."""
    one.pane.info = replace(one.pane.info, activity=int(time.time()) - 600)
    one.shows(box())
    one.fails()
    one.passes(3)
    assert one.wait == "none"
    one.passes(0)
    one.pane.screen = waiting(soon()[0])
    one.app.state.monitor.tick()
    assert one.wait == "none"  # settled: a quiet pane is left alone again


@pytest.mark.parametrize("last", [box(), "● A view without a box"])
def test_reading_it_each_round_ends_at_its_time_at_the_latest(one: Limited, last: str) -> None:
    one.shows(waiting(soon()[0]))
    assert not unsettled(one.live.failure)  # its lines stand: nothing to look for
    one.shows(box())
    assert unsettled(one.live.failure)
    one.ahead += 3 * 3600
    one.shows(last)
    assert not unsettled(one.live.failure) and one.wait == "waits"


@pytest.mark.parametrize("under", [SHORTLY, None])
def test_one_kept_by_an_older_version_goes_by_the_clock_at_once(one: Limited, under: str | None) -> None:
    """Its time has long passed: it does not become quiet now."""
    now = datetime.now(UTC)
    said, _ = soon(-3)
    old = FailedTurn(
        ErrorKind.USAGE_LIMIT, time.monotonic() - 5 * 3600, source="hook", since=now - timedelta(hours=5),
        resets_at=now - timedelta(hours=3),
    )  # fmt: skip
    one.live.failure = old
    one.shows(box(under) if under else waiting(said))
    assert one.wait == "waits"
    found = continues_of(one.app.state.sessions.get(one.sid), datetime.now(UTC))
    assert found is not None and found.state == "over"


# --- kept, and sent -------------------------------------------------------------------------------------------

LIMIT = FailedTurn(ErrorKind.USAGE_LIMIT, 0.0, "made up", "rate_limit", wait="waits", wait_until=AT)


def test_it_is_kept_over_a_restart_with_nothing_of_the_screen(one: Limited) -> None:
    said, at = soon()
    one.shows(waiting(said))
    kept = one.app.state.sessions.repo.load_failed_turn(one.sid)
    assert kept is not None and "Continuing" not in kept
    read = FailedTurn.load(kept)
    assert read is not None and (read.wait, read.wait_until) == ("waits", at)


@pytest.mark.parametrize("more", [{"wait": "sleeps"}, {"wait_until": None}, {"wait_until": "2027-01-04T15:45:00"}])
def test_a_kept_word_it_cannot_use_is_dropped_alone(more: dict[str, Any]) -> None:
    read = FailedTurn.load(json.dumps(json.loads(LIMIT.dump()) | more))
    assert read is not None and read.kind is ErrorKind.USAGE_LIMIT
    assert (read.wait, read.wait_until) == (None, None)


def test_one_kept_before_this_was_told_reads_as_not_told() -> None:
    old = json.loads(LIMIT.dump())
    del old["wait"], old["wait_until"]
    read = FailedTurn.load(json.dumps(old))
    assert read is not None and (read.wait, read.wait_until) == (None, None)


@pytest.mark.parametrize("wait", ["waits", "stale"])
@pytest.mark.parametrize("until", [None, "2027-01-04T15:45:00"])
def test_the_hub_takes_one_without_a_time_or_a_zone_as_not_told(wait: str, until: str | None) -> None:
    told = {"kind": "usage_limit", "since": datetime.now(UTC).isoformat(), "wait": wait, "wait_until": until}
    read = TurnError.model_validate(told)
    assert (read.wait, read.wait_until) == (None, None)
    good = TurnError.model_validate(told | {"wait_until": "2027-01-04T15:45:00+01:00"})
    assert good.wait == wait and good.wait_until is not None
