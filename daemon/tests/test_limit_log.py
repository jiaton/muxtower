"""What is written down of a session at a limit (`sessions/limit_log.py`), through its real hooks and screens. Made-up
data only."""

import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.runtimes.errors import ErrorKind
from muxtower.sessions.failures import FailedTurn
from muxtower.sessions.limit_resume import LINE
from tests import screens
from tests.fakes import FakeTmux
from tests.test_fresh_start import Clock, _hook, _launch

WAITS = "Usage limit reached · limit resets 3:45pm\nContinuing automatically at 3:45pm · esc to cancel"
SHORTLY = "Usage limit reached\nContinuing shortly"
MENU = "What do you want to do?\n  Wait here, then continue automatically"
FIRED = "quota_auto_resume_fired"
TASK = "[muxtower task from Builder (dev) · ab12] Look"


class Limited:
    """A session whose clock for this log alone goes on by hand. Its limit resets about two hours after it."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path, caplog: pytest.LogCaptureFixture) -> None:
        self.app, self.caplog = app, caplog
        self.sid, self.pane, self.headers = _launch(app, tmux, folder, Clock())
        self.log, self.ahead = app.state.sessions.limits, timedelta()
        self.log.clock = lambda: datetime.now(UTC) + self.ahead
        caplog.set_level(logging.INFO, "muxtower.limits")

    def fails(self, text: str | None = None, code: str = "rate_limit") -> None:
        at = (datetime.now() + timedelta(hours=2)).strftime("%I:%M%p").lstrip("0").lower()
        self.hook("StopFailure", error=code, last_assistant_message=text or f"You've hit your limit · resets {at}")

    def hook(self, name: str, **fields: object) -> None:
        _hook(self.app, self.headers, hook_event_name=name, **fields)

    def says(self, kind: str) -> None:
        self.hook("Notification", notification_type=kind, message="made up")

    def shows(self, text: str = "") -> None:
        self.pane.screen = f"{text}\n{screens.IDLE_BOX}"
        self.app.state.monitor.tick()

    def goes_on(self, until: timedelta) -> None:
        """Looked at every minute, as the loop does far more often."""
        while self.ahead < until:
            self.ahead = min(until, self.ahead + timedelta(minutes=1))
            self.app.state.monitor.tick()

    def to_reset(self, minutes: float) -> None:
        """To that long after the reset (before it: negative)."""
        reset = self.log._watches[self.sid].reset
        assert reset is not None
        self.goes_on(reset - datetime.now(UTC) + timedelta(minutes=minutes))

    def settles(self) -> None:
        self.goes_on(self.ahead + timedelta(minutes=1))

    def lines(self, what: str = "") -> list[str]:
        return [r.getMessage() for r in self.caplog.records if r.name == "muxtower.limits" and
                r.getMessage().startswith(what)]  # fmt: skip

    def ended(self) -> dict[str, str]:
        [line] = self.lines("ended")
        return {key: value.strip('"') for key, value in re.findall(r'(\w+)=("[^"]*"|\S+)', line)}


@pytest.fixture
def one(app: FastAPI, tmux: FakeTmux, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> Limited:
    return Limited(app, tmux, tmp_path, caplog)


def test_the_lines_of_a_limit_it_waited_out(one: Limited) -> None:
    one.fails()
    [failed] = one.lines()
    head = f"session={one.sid} agent=claude-code after="
    assert re.fullmatch(
        rf"failed {head}0 source=hook code=rate_limit rule=usage-limit reset=\d{{4}}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00",
        failed,
    )
    one.shows(WAITS)
    one.shows(WAITS + "\n")  # drawn again
    one.to_reset(-1)
    one.shows(SHORTLY)
    one.to_reset(1)
    one.hook("UserPromptSubmit", prompt="continue")
    one.app.state.monitor.tick()
    one.says(FIRED)  # behind the prompt: still taken in
    assert one.lines("ended") == []
    one.settles()
    shown = [re.sub(r".*rule=\S+ ", "", line) for line in one.lines("screen")]
    assert shown == ["trial=waits", "trial=shortly"]
    assert [line.rsplit("event=")[1] for line in one.lines("hook")] == [
        "UserPromptSubmit", f"Notification:{FIRED}"]  # fmt: skip
    told = one.ended()
    assert (told["how"], told["by"], told["fired"], told["verdict"]) == ("a turn began", "no head", "yes", "right")
    assert 55 <= int(told["from_reset"]) <= 65
    count = len(one.lines())
    one.shows()
    one.hook("Stop")
    one.settles()
    assert len(one.lines()) == count


@pytest.mark.parametrize(
    ("shows", "turn", "prompt", "fired", "verdict"),
    [
        (WAITS, 2, "continue", False, "right"),
        (WAITS, None, None, False, "false wait"),
        (WAITS, 12, "continue", False, "false wait"),
        (WAITS, None, None, True, "unclear"),  # it tried, and no turn came
        (WAITS, -30, "continue", False, "unclear"),  # a prompt in between
        (WAITS, 2, TASK, False, "unclear"),
        (WAITS, 2, LINE, False, "unclear"),
        ("", None, None, False, "right"),
        ("", 2, "continue", False, "unclear"),
        ("", 2, "continue", True, "missed wait"),
        (SHORTLY, None, None, False, "right"),
        (MENU, None, None, False, "right"),
    ],
)
def test_the_verdict(one: Limited, shows: str, turn: int | None, prompt: str | None, fired: bool, verdict: str) -> None:
    one.fails()
    one.shows(shows)
    one.to_reset(turn if turn is not None else 1)
    if fired:
        one.says(FIRED)
    if prompt is not None:
        one.hook("UserPromptSubmit", prompt=prompt)
        one.settles()
    else:
        one.to_reset(14)
        assert one.lines("ended") == []
        one.to_reset(16)
    told = one.ended()
    assert told["verdict"] == verdict and told["how"] == ("a turn began" if prompt else "time up")
    assert told["by"] == ("none seen" if prompt is None else "muxtower" if prompt in (TASK, LINE) else "no head")


def test_esc_or_a_sleep_makes_it_unclear(one: Limited) -> None:
    one.fails()
    one.shows(WAITS)
    one.to_reset(-60)
    one.shows()  # the line went away long before the time
    one.to_reset(16)
    assert one.ended()["verdict"] == "unclear"
    one.caplog.clear()
    one.ahead = timedelta()
    one.fails()
    one.shows(WAITS)
    one.ahead = timedelta(hours=3)
    one.app.state.monitor.tick()
    assert one.ended()["verdict"] == "unclear"


def test_a_new_failure_ends_the_first_and_begins_another(one: Limited) -> None:
    one.fails()
    one.fails()
    assert [line.split()[0] for line in one.lines()] == ["failed", "hook", "ended", "failed"]
    assert one.ended()["how"] == "a new failure"


def test_a_session_that_went(one: Limited) -> None:
    one.fails()
    one.hook("SessionEnd")
    one.settles()
    assert one.ended()["how"] == "session over"
    one.caplog.clear()
    one.fails()
    one.app.state.sessions.live.pop(one.sid)
    one.log.tick(lambda _sid: False)
    assert one.ended()["how"] == "session over"


def test_words_no_rule_knows_and_no_reset_time(one: Limited) -> None:
    one.fails("Slow down a little")
    assert one.lines()[0].endswith("code=rate_limit rule=none reset=none")
    one.goes_on(timedelta(minutes=59))
    assert one.lines("ended") == []
    one.goes_on(timedelta(minutes=61))
    told = one.ended()
    assert (told["how"], told["from_reset"], told["verdict"]) == ("time up", "unknown", "unclear")


def test_another_failure_is_none_of_it(one: Limited) -> None:
    one.fails("API Error: 529 overloaded", code="server_error")
    one.shows()
    one.says("idle_prompt")
    assert one.lines() == []
    one.says(FIRED)  # of a limit nobody told of
    assert one.lines() == [f"hook session={one.sid} agent=claude-code after=unknown event=Notification:{FIRED}"]


def test_a_wait_on_the_screen_with_no_limit_told_is_one_line_an_hour(one: Limited) -> None:
    one.shows("Continuing with the next file\n" + MENU)  # neither says that it waits
    assert one.lines() == []
    for text in (WAITS, "", SHORTLY):
        one.shows(text)
    [line] = one.lines()
    assert re.fullmatch(rf"screen session={one.sid} agent=claude-code after=unknown rule=\S+ trial=waits", line)
    one.goes_on(timedelta(minutes=61))
    one.shows(SHORTLY + "\n")
    assert len(one.lines()) == 2 and one.lines()[1].endswith("trial=shortly") and one.log._watches == {}


def test_a_new_quota_hook_is_written_as_it_is_and_only_fired_counts(one: Limited) -> None:
    one.says("quota_made_up")
    assert one.lines() == [f"hook session={one.sid} agent=claude-code after=unknown event=Notification:quota_made_up"]
    one.fails()
    one.shows()
    for kind in ("quota_made_up", "quota_Made up", "quota_" + "a" * 41, "my quota_made_up"):
        one.says(kind)
    told = [line.rsplit("event=")[1] for line in one.lines("hook")[1:]]
    assert told == ["Notification:quota_made_up", "Notification:other"]
    one.to_reset(16)
    assert one.ended()["fired"] == "no" and one.ended()["verdict"] == "right"


def test_two_sources_of_one_failure_are_one(one: Limited) -> None:
    svc, began = one.app.state.sessions, datetime.now(UTC)
    for source, later in (("screen", 0), ("transcript", 20), ("transcript", 20), ("transcript", 20)):
        failure = FailedTurn(ErrorKind.USAGE_LIMIT, 0.0, source=source, since=began + timedelta(seconds=later))
        one.log.failure(one.sid, "claude-code", failure, svc.runtimes.get("claude-code").errors)
    assert [line.split()[0] for line in one.lines()] == ["failed"]
    one.ahead = timedelta(seconds=90)
    one.says("idle_prompt")
    assert " after=90 " in one.lines("hook")[0] or " after=89 " in one.lines("hook")[0]


def test_each_hook_once_a_minute(one: Limited) -> None:
    one.fails()
    for _ in range(3):
        one.says("idle_prompt")
        one.says("auth_success")
    assert len(one.lines("hook")) == 2
    one.goes_on(timedelta(minutes=2))
    one.says("idle_prompt")
    assert len(one.lines("hook")) == 3


def test_one_kept_over_a_restart_is_watched_on_and_an_old_one_is_not(one: Limited) -> None:
    one.fails()
    svc, record = one.app.state.sessions, one.app.state.sessions.record(one.sid)
    failure = FailedTurn.load(svc.live_of(one.sid).failure.dump())
    for ahead, count in ((timedelta(hours=1), 1), (timedelta(hours=3), 0)):
        one.caplog.clear()
        one.log._watches.clear()
        one.ahead = ahead
        svc.live_of(one.sid).failure = failure
        svc.refresh(record, svc.live_of(one.sid), svc.effective(record).state)
        assert len(one.lines("failed")) == count
        assert all("rule=not-kept" in line for line in one.lines("failed"))


def test_nothing_that_was_said_is_in_any_line(one: Limited) -> None:
    mark = "zanzibar"
    record = one.app.state.sessions.record(one.sid)
    record.name = f"name {mark}"
    one.app.state.sessions.repo.upsert(record)
    one.fails(f"You've hit your limit {mark}", code=mark)
    every = {"prompt": mark, "message": mark, "cwd": f"/srv/{mark}", "error": mark, "title": mark, "source": mark,
             "transcript_path": f"/srv/{mark}/a.jsonl", "tool_name": mark, "tool_input": {mark: mark},
             "last_assistant_message": mark, "permission_mode": mark, "account": mark}  # fmt: skip
    one.hook("Notification", notification_type=mark, **every)
    one.hook(mark, **every)
    one.fails(f"You've hit your limit {mark}", code=mark)
    one.shows(f"{WAITS}\n{mark}")
    one.hook("UserPromptSubmit", **every)
    one.settles()
    assert {line.split()[0] for line in one.lines()} == {"failed", "hook", "screen", "ended"}
    assert "code=other" in one.lines("failed")[0] and "event=Notification:other" in " ".join(one.lines())
    assert mark not in " ".join(one.lines())


def test_a_fault_in_it_harms_nothing(one: Limited, monkeypatch: pytest.MonkeyPatch) -> None:
    def breaks() -> datetime:
        raise RuntimeError("zanzibar")

    one.log.clock = breaks
    one.fails()
    one.shows(WAITS)
    one.hook("UserPromptSubmit", prompt="go on")
    assert one.app.state.directory.get(one.sid).state == "busy" and "zanzibar" not in one.caplog.text
    assert "limits log: RuntimeError" in one.caplog.text
