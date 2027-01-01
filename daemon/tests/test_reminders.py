"""A single time that is only a push, and no device took it (`triggers/reminders.py`): tried again for up to an hour,
never twice where one may have it. Made-up data only."""

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.notify.ports import Reached, SendResult, StoredSubscription
from muxtower.runtimes.models import AgentState
from muxtower.triggers.engine import TimerEngine
from muxtower.triggers.plans import RunState
from tests.fakes import FakeTmux
from tests.test_push_devices import pair, save
from tests.timers import NOON, Hub

TOOK, NONE, DOUBT, NOBODY = Reached(1, 0, 1), Reached(0, 0, 2), Reached(0, 1, 2), Reached(0, 0, 0)
NOT_TAKEN = "no device took the push"


class Reminder(Hub):
    """One due at 12:10 UTC, 13:10 for the owner. `tries`: when each went out, in minutes after that; `next`: what
    becomes of it."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path) -> None:
        super().__init__(app, tmux, folder)
        self.tries: list[float] = []
        self.said_due: list[str | None] = []
        self.next: Reached | BaseException = NONE
        self.text = ""
        self.service.remind = self._remind
        made = self.client.post("/v1/triggers", headers=self.auth, json={
            "name": "water", "instruction": "Water the plants", "action": {"kind": "notify"},
            "plan": {"when": {"kind": "once", "at": "2027-01-04T12:10:00+00:00"}}})  # fmt: skip
        assert made.status_code == 201, made.text
        self.tid = str(made.json()["trigger"]["id"])

    def _remind(self, _name: str, body: str, due: str | None) -> Reached:
        self.tries.append(self.after)
        self.said_due.append(due)
        self.text = body
        if isinstance(self.next, BaseException):
            raise self.next
        return self.next

    @property
    def after(self) -> float:
        return round((self.clock - NOON) / timedelta(minutes=1) - 10, 2)

    def late(self, minutes: float) -> float | None:
        """A round that long after its time; when the engine wants the next one, told the same way."""
        following = self.at(10 + minutes)
        return None if following is None else round((following - NOON) / timedelta(minutes=1) - 10, 2)

    def starts_again(self) -> None:
        self.engine = TimerEngine(self.service, self.app.state.team_tasks)
        self.engine.clock = lambda: self.seconds

    @property
    def state(self) -> tuple[Any, ...]:
        run = self.run(self.tid)
        return run.number, str(run.state), run.result and str(run.result), run.detail


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Reminder:
    return Reminder(app, tmux, tmp_path)


def test_it_is_tried_eight_times_within_the_hour_and_then_failed(hub: Reminder) -> None:
    wants: float | None = 0
    while wants is not None and len(hub.tries) < 20:
        for early in (0.5, 0.01):  # a round for another reason sends nothing early, and still knows the time
            if wants - early > max(hub.tries, default=-10):
                assert hub.late(wants - early) == wants
        wants = hub.late(wants)
        assert hub.state[:2] == (1, "ended" if wants is None else "waiting")
        assert not hub.engine.waits()  # no session's change matters to it
    assert hub.tries == [0, 1, 2, 5, 10, 20, 40, 60]
    assert hub.said_due == [None, *["13:10"] * 7]
    assert hub.state == (1, "ended", "failed", NOT_TAKEN) and len(hub.runs(hub.tid)) == 1 and hub.pushes == []
    plan = hub.get(hub.tid).plan
    assert plan is not None and plan.runs == 1 and plan.ended is not None and plan.ended.why == "once"
    hub.late(80)
    assert len(hub.tries) == 8


def test_when_it_was_first_tried_stays(hub: Reminder) -> None:
    first = []
    for minute in (0, 1, 2, 60):
        hub.late(minute)
        first.append(hub.run(hub.tid).handed_at)
    assert first == [NOON + timedelta(minutes=10)] * 4


def test_one_that_gets_through_is_the_last(hub: Reminder) -> None:
    hub.late(0)
    hub.next = TOOK
    for minute in (1, 2, 5, 70):
        hub.late(minute)
    assert hub.tries == [0, 1] and hub.state == (1, "ended", "finished", None) and hub.pushes == []


@pytest.mark.parametrize("after", [0, 1])
def test_with_no_device_left_it_failed_at_once(hub: Reminder, after: int) -> None:
    for minute in range(after):
        hub.late(minute)
    hub.next = NOBODY
    hub.late(after)
    hub.late(10)
    assert len(hub.tries) == after + 1 and hub.state == (1, "ended", "failed", "no device has notifications on")


@pytest.mark.parametrize("doubt", [DOUBT, RuntimeError("made up")])
@pytest.mark.parametrize("after", [0, 1])
def test_one_that_may_have_gone_out_is_told_once_with_its_text(
    hub: Reminder, doubt: Reached | BaseException, after: int
) -> None:
    for minute in range(after):
        hub.late(minute)
    hub.next = doubt
    for minute in (after, 2, 5, 70):
        hub.late(minute)
    assert len(hub.tries) == after + 1
    assert hub.state == (1, "ended", "not_known", "it cannot be told whether its push went out")
    [(_, said)] = hub.pushes
    assert "cannot be told whether its push went out" in said and "Water the plants" in said


@pytest.mark.parametrize("says", [TOOK, NONE, DOUBT, NOBODY])
def test_deleted_while_a_try_is_out(hub: Reminder, caplog: pytest.LogCaptureFixture, says: Reached) -> None:
    def remind(name: str, body: str, due: str | None) -> Reached:
        _deleted(hub)
        return hub._remind(name, body, due)

    hub.service.remind, hub.next = remind, says
    hub.late(0)
    hub.late(5)
    assert hub.tries == [0] and hub.pushes == [] and "Traceback" not in caplog.text


def test_a_stop_in_a_try_is_such_a_doubt(hub: Reminder) -> None:
    hub.late(0)
    hub.next = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        hub.late(1)
    assert hub.run(hub.tid).state is RunState.TYPING
    hub.next = TOOK
    hub.starts_again()
    hub.late(2)
    hub.late(5)
    assert hub.tries == [0, 1] and len(hub.pushes) == 1
    assert hub.state == (1, "ended", "not_known", "it cannot be told whether its push went out")


def test_a_restart_between_two_tries_neither_loses_nor_doubles_it(hub: Reminder) -> None:
    hub.late(0)
    hub.late(1)
    hub.starts_again()
    assert hub.late(3) == 5  # one at once, then the steps that are left
    hub.starts_again()
    assert hub.late(7) == 10
    hub.next = TOOK
    hub.late(10)
    assert hub.tries == [0, 1, 3, 7, 10] and hub.state == (1, "ended", "finished", None)


@pytest.mark.parametrize("restart", [True, False])
def test_off_until_the_hour_was_over_it_failed_without_a_try(hub: Reminder, restart: bool) -> None:
    hub.late(0)
    if restart:
        hub.starts_again()
    hub.late(61.5)
    assert hub.tries == [0] and hub.state == (1, "ended", "failed", NOT_TAKEN)


def test_late_at_first_it_says_so_and_has_its_whole_hour(hub: Reminder) -> None:
    assert hub.late(90) == 91
    hub.late(150)
    assert hub.tries == [90, 150] and hub.said_due == ["13:10"] * 2 and hub.state[2] == "failed"


def _paused(hub: Reminder) -> None:
    hub.patch(hub.tid, enabled=False)


def _deleted(hub: Reminder) -> None:
    assert hub.client.delete(f"/v1/triggers/{hub.tid}", headers=hub.auth).status_code == 204


@pytest.mark.parametrize("act", [_paused, _deleted])
def test_paused_or_deleted_nothing_more_goes_out(hub: Reminder, act: Callable[[Reminder], None]) -> None:
    hub.late(0)
    act(hub)
    for minute in (1, 2, 5, 60, 70):
        hub.late(minute)
    assert hub.tries == [0] and hub.pushes == []


def test_paused_and_given_a_new_time_it_is_one_run_and_one_push(hub: Reminder) -> None:
    hub.late(0)
    _paused(hub)
    hub.next = TOOK
    hub.patch(hub.tid, enabled=True, plan={"when": {"kind": "once", "at": "2027-01-04T12:40:00+00:00"}})
    for minute in (1, 2, 5, 29, 30, 31, 60):
        hub.late(minute)
    assert hub.tries == [0, 30] and hub.said_due == [None, None]
    assert [r[1:3] for r in hub.runs(hub.tid)] == [("ended", "skipped"), ("ended", "finished")]


NEW_TIME = {"when": {"kind": "once", "at": "2027-01-04T12:40:00+00:00"}}


@pytest.mark.parametrize("tries", [1, 2])
@pytest.mark.parametrize(
    ("change", "goes_on"), [({"plan": NEW_TIME}, [30.0]), ({"enabled": False}, [])], ids=["new time", "paused"]
)
def test_changed_while_a_try_is_out(hub: Reminder, tries: int, change: dict[str, Any], goes_on: list[float]) -> None:
    def remind(name: str, body: str, due: str | None) -> Reached:
        said = hub._remind(name, body, due)
        if len(hub.tries) == tries:
            hub.patch(hub.tid, **change)
        return said

    hub.service.remind = remind
    before = [0.0, 1.0][:tries]
    for minute in before:
        hub.late(minute)
    hub.next = TOOK
    for minute in (2, 5, 10, 20, 29, 30, 31, 60, 70):
        hub.late(minute)
    assert hub.tries == before + goes_on and hub.pushes == []


@pytest.mark.parametrize("while_out", [False, True])
def test_made_one_for_a_session_it_waits_for_that_as_any_run(hub: Reminder, while_out: bool) -> None:
    agent = hub.agent()
    hub.says(agent, state=AgentState.BUSY)

    def change() -> None:
        hub.patch(hub.tid, action={"kind": "deliver", "to": agent})

    def remind(name: str, body: str, due: str | None) -> Reached:
        said = hub._remind(name, body, due)
        change()
        return said

    if while_out:
        hub.service.remind = remind
    hub.late(0)
    if not while_out:
        change()
    hub.late(0.5)
    plan = hub.get(hub.tid).plan
    assert hub.runs(hub.tid) == [(None, "waiting", None, "busy", 1)] and hub.run(hub.tid).handed_at is None
    assert hub.engine.waits() and plan is not None and plan.runs == 0
    hub.says(agent)
    hub.late(3)
    hub.late(5)
    plan = hub.get(hub.tid).plan
    assert hub.tries == [0] and len(hub.held()) == 1 and plan is not None and plan.runs == 1
    hub.over(hub.tid)
    assert [r[:3] for r in hub.runs(hub.tid)] == [(1, "ended", "finished")]


def test_the_next_try_has_the_text_as_it_is_then(hub: Reminder) -> None:
    hub.late(0)
    hub.patch(hub.tid, instruction="Water the herbs")
    hub.next = TOOK
    hub.late(1)
    assert hub.text == "Water the herbs" and hub.state == (1, "ended", "finished", None)


def test_changed_between_the_look_and_the_mark_it_does_not_go(hub: Reminder) -> None:
    hub.late(0)
    as_read, run = hub.get(hub.tid), hub.run(hub.tid)
    hub.patch(hub.tid, instruction="Water the herbs")
    assert hub.engine.reminders.next(as_read, run) is None and hub.run(hub.tid).state is RunState.WAITING


def test_run_now_within_the_hour_is_its_next_try(hub: Reminder) -> None:
    hub.late(0)
    hub.late(1)
    hub.clock = NOON + timedelta(minutes=11.5)
    hub.press(hub.tid)
    assert hub.late(1.5) == 2
    assert hub.late(2) == 5 and hub.tries == [0, 1, 1.5, 2]
    hub.late(60)
    assert len(hub.runs(hub.tid)) == 1 and hub.state == (1, "ended", "failed", NOT_TAKEN)


def test_run_now_before_its_time_is_not_tried_again(hub: Reminder) -> None:
    hub.service.push = lambda _name, _body: 0
    hub.press(hub.tid)
    hub.at(1)
    hub.at(2)
    assert hub.tries == [] and hub.state == (1, "ended", "failed", NOT_TAKEN)
    hub.late(0)  # and its own time still comes
    assert hub.tries == [0] and hub.state[:2] == (2, "waiting")


# --- by device --------------------------------------------------------------------------------------------


class Sender:
    public_key = "pk"

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.does: dict[str, SendResult] = {}

    def send(self, sub: StoredSubscription, payload: str) -> SendResult:
        device = sub.endpoint.rsplit("/", 1)[1]
        self.sent.append((device, payload))
        return self.does.get(device, "refused")


@pytest.mark.parametrize(
    ("laptop", "tablet", "ends"),
    [
        ("sent", "unknown", "finished"),
        ("unknown", "sent", "finished"),
        ("refused", "unknown", "not_known"),
        ("gone", "unknown", "not_known"),
        ("refused", "refused", None),
        ("gone", "refused", None),
        ("gone", "gone", "failed"),
    ],
)
def test_several_devices(hub: Reminder, laptop: SendResult, tablet: SendResult, ends: str | None) -> None:
    push, sender = hub.app.state.push, Sender()
    push.sender, hub.service.remind = sender, push.notify_reminder
    first, second = pair(hub.app, "laptop"), pair(hub.app, "tablet")
    assert save(hub.app, first, "laptop") == save(hub.app, second, "tablet") == 200
    sender.does = {"laptop": laptop, "tablet": tablet}
    hub.late(0)
    assert hub.state[2] == ends
    if ends is None:  # a device paired meanwhile gets the next try, which says when it was due
        assert save(hub.app, pair(hub.app, "phone-2"), "phone-2") == 200
        sender.sent.clear()
        sender.does["phone-2"] = "sent"
        hub.late(1)
        assert "phone-2" in [device for device, _ in sender.sent] and hub.state[2] == "finished"
        assert all("Trigger water, due 13:10" in payload for _, payload in sender.sent)


def test_the_app_wires_it(app: FastAPI) -> None:
    assert app.state.trigger_service.remind == app.state.push.notify_reminder
