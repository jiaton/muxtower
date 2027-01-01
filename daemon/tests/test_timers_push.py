"""A timer that is only a push: its text to the owner's devices, once, and no session at all. Made-up data only."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.triggers.plans import PausedBy, RunState
from tests.fakes import FakeTmux
from tests.test_push import FakeSender
from tests.test_push_devices import pair, revoke, save
from tests.timers import Hub

ONCE = {"kind": "once", "at": "2027-01-04T12:10:00+00:00"}


class Pusher(Hub):
    def reminder(self, **plan: Any) -> str:
        made = self.client.post("/v1/triggers", headers=self.auth, json={
            "name": "water", "instruction": "Water the plants", "action": {"kind": "notify"},
            "plan": {"when": {"kind": "every", "seconds": 600}, **plan}})  # fmt: skip
        assert made.status_code == 201, made.text
        return str(made.json()["trigger"]["id"])


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Pusher:
    return Pusher(app, tmux, tmp_path)


def test_each_time_is_one_push_of_its_text_and_nothing_else(hub: Pusher) -> None:
    tid = hub.reminder()
    hub.at(10)
    hub.at(11)
    assert hub.pushes == [("water", "Water the plants")]
    assert hub.runs(tid) == [(1, "ended", "finished", None, 1)] and hub.run(tid).session_id is None
    hub.at(20)
    assert len(hub.pushes) == 2 and hub.get(tid).plan.runs == 2 and hub.held() == [] and hub.tmux.panes == {}


def test_one_that_goes_off_once_ends_with_it(hub: Pusher) -> None:
    tid = hub.reminder(when=ONCE)
    hub.at(10)
    hub.at(20)
    assert len(hub.pushes) == 1 and hub.get(tid).plan.ended.why == "once"


def test_run_now_pushes_too_and_is_not_counted(hub: Pusher) -> None:
    tid = hub.reminder()
    hub.press(tid)
    hub.at(1)
    assert len(hub.pushes) == 1 and hub.get(tid).plan.runs == 0


@pytest.mark.parametrize("raises", [True, False])
def test_one_that_reached_no_device_failed(hub: Pusher, raises: bool) -> None:
    tid = hub.reminder()

    def push(_name: str, _body: str) -> int:
        if raises:
            raise RuntimeError("no way out")
        return 0

    hub.service.push = push
    hub.at(10)
    assert hub.runs(tid) == [(1, "ended", "failed", None, 1)]
    assert hub.run(tid).detail == ("it could not be pushed" if raises else "no device took the push")
    hub.at(20)
    hub.at(30)
    assert hub.get(tid).paused_by is PausedBy.FAILURES


def test_a_stop_before_it_went_out_never_pushes_it_twice(hub: Pusher) -> None:
    tid = hub.reminder(when=ONCE)

    def stops(_name: str, _body: str) -> int:
        raise KeyboardInterrupt

    push, hub.service.push = hub.service.push, stops
    with pytest.raises(KeyboardInterrupt):
        hub.at(10)
    assert hub.run(tid).state is RunState.TYPING
    hub.service.push = push
    hub.at(11)
    assert hub.runs(tid) == [(1, "ended", "not_known", None, 1)]
    [(_, said)] = hub.pushes  # a single one: that it may not have come
    assert "its push" in said and "Water the plants" in said


def test_a_daemon_from_before_cannot_read_its_plan(hub: Pusher) -> None:
    hub.reminder()
    with hub.store.db.connect() as conn:
        assert json.loads(conn.execute("SELECT spec FROM trigger_plans").fetchone()["spec"])["place"] == "push"


def test_the_owner_makes_one_of_any_timer_and_back(hub: Pusher) -> None:
    agent = hub.agent()
    tid = hub.timer(agent)
    hub.patch(tid, action={"kind": "notify"})
    hub.at(10)
    assert len(hub.pushes) == 1 and hub.held() == []
    hub.patch(tid, action={"kind": "deliver", "to": agent})
    hub.at(20)
    assert len(hub.pushes) == 1 and len(hub.held()) == 1


def test_it_goes_to_the_devices_paired_then(hub: Pusher) -> None:
    """One device's pairing ends: the other still gets it. No device left: the run failed, and the timer stays on."""
    push = hub.app.state.push
    sender = push.sender = FakeSender()
    hub.service.push = push.notify_trigger
    laptop, tablet = pair(hub.app, "laptop"), pair(hub.app, "tablet")
    assert save(hub.app, laptop, "laptop") == save(hub.app, tablet, "tablet") == 200
    tid = hub.reminder()

    def reached(minute: int) -> list[str]:
        sent = len(sender.sent)
        hub.at(minute)
        assert all("Water the plants" in payload for _, payload in sender.sent[sent:])
        return sorted(endpoint.rsplit("/", 1)[1] for endpoint, _ in sender.sent[sent:])

    assert reached(10) == ["laptop", "tablet"]
    assert revoke(hub.app, "tablet", laptop) == 204
    assert reached(20) == ["laptop"] and hub.runs(tid)[-1][:3] == (2, "ended", "finished")
    assert revoke(hub.app, "laptop", laptop) == 204  # itself
    assert reached(30) == [] and hub.runs(tid)[-1][:3] == (3, "ended", "failed")
    assert hub.run(tid).detail == "no device took the push" and hub.get(tid).enabled
