"""The owner's Restart of the concierge: one new one in place of the one that runs, whatever else starts it at that
moment, and every trigger aimed at it goes on there. Made-up data only."""

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.triggers.models import DeliverAction
from tests.fakes import FakeTmux, is_concierge
from tests.test_concierge_timers import Assistant

pytestmark = pytest.mark.usefixtures("signed_in")
URL = "/v1/concierge/restart"


@pytest.fixture
def hub(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> Assistant:
    app = make_app(**{"concierge.enabled": True, "concierge.cwd": tmp_path / "home"})
    return Assistant(app, tmux, tmp_path)


def restart(hub: Assistant, seen: str | None = None) -> tuple[int, dict[str, Any]]:
    answer = hub.client.post(URL, headers=hub.auth, json={"session_id": seen or hub.sid})
    return answer.status_code, answer.json()


def rows(hub: Assistant, action: str) -> list[tuple[str, str, str]]:
    with hub.app.state.audit.db.connect() as conn:
        found = conn.execute("SELECT actor, session_id, detail FROM audit_log WHERE action = ?", (action,)).fetchall()
    return [(r["actor"], r["session_id"], r["detail"]) for r in found]


class Slow:
    """Its start stands still until `go`."""

    def __init__(self, hub: Assistant, monkeypatch: pytest.MonkeyPatch) -> None:
        self.inside, self.go, self.calls = threading.Event(), threading.Event(), 0
        self.start = hub.app.state.sessions.start_concierge
        monkeypatch.setattr(hub.app.state.sessions, "start_concierge", self)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.calls += 1
        self.inside.set()
        self.go.wait(10)
        return self.start(*args, **kwargs)


def test_a_new_one_takes_its_place_and_the_one_before_is_archived(hub: Assistant) -> None:
    concierge, old, tid = hub.app.state.concierge, hub.sid, hub.makes(every=10)
    concierge.watch(hub.other)
    status, told = restart(hub)
    new = told["session_id"]
    assert status == 200 and new == concierge.session_id != old
    assert hub.app.state.directory.get(old).archived_at is not None  # kept to read
    action = hub.get(tid).action
    assert isinstance(action, DeliverAction) and action.to == new
    assert concierge.state.watched == [hub.other]
    assert rows(hub, "concierge_restart") == [("phone", new, f"{old} → {new}")]
    pane = [p for p in hub.tmux.panes.values() if is_concierge(p)][-1]
    assert "Restarted by muxtower for you; my earlier conversation is under Archived." in " ".join(pane.argv)


def test_a_second_press_finds_it_done(hub: Assistant) -> None:
    old = hub.sid
    first, second = restart(hub, old), restart(hub, old)
    assert first == second and first[0] == 200
    assert len(rows(hub, "concierge_restart")) == 1


def test_two_presses_at_once_are_one_restart(hub: Assistant, monkeypatch: pytest.MonkeyPatch) -> None:
    slow, old = Slow(hub, monkeypatch), hub.sid
    answers: list[tuple[int, dict[str, Any]]] = []
    presses = [threading.Thread(target=lambda: answers.append(restart(hub, old))) for _ in range(2)]
    presses[0].start()
    assert slow.inside.wait(5)
    presses[1].start()
    presses[1].join(0.5)  # time enough to answer, if it did not wait for the first
    assert answers == []
    slow.go.set()
    for press in presses:
        press.join(10)
    assert slow.calls == 1 and answers[0] == answers[1] and answers[0][0] == 200


def test_a_press_while_its_own_loop_starts_one_gets_that_one(hub: Assistant, monkeypatch: pytest.MonkeyPatch) -> None:
    concierge, old = hub.app.state.concierge, hub.sid
    hub.app.state.sessions.forget(old)  # it ended by itself
    slow = Slow(hub, monkeypatch)
    looks = threading.Thread(target=concierge.ensure)
    looks.start()
    assert slow.inside.wait(5)
    answers: list[tuple[int, dict[str, Any]]] = []
    press = threading.Thread(target=lambda: answers.append(restart(hub, old)))
    press.start()
    press.join(0.5)
    slow.go.set()
    looks.join(10)
    press.join(10)
    assert slow.calls == 1 and answers == [(200, {"session_id": concierge.session_id})]


def test_a_setting_changed_while_it_starts_is_not_forgotten(hub: Assistant, monkeypatch: pytest.MonkeyPatch) -> None:
    concierge, slow = hub.app.state.concierge, Slow(hub, monkeypatch)
    press = threading.Thread(target=lambda: restart(hub))
    press.start()
    assert slow.inside.wait(5)
    concierge.setting_changed("concierge.model", "opus")
    slow.go.set()
    press.join(10)
    first = concierge.session_id
    concierge._apply_changes()
    assert slow.calls == 2 and concierge.session_id != first

    concierge.setting_changed("concierge.model", "sonnet")
    available, concierge.starts.available = concierge.starts.available, lambda _runtime: False
    assert restart(hub, concierge.session_id)[0] == 409
    concierge.starts.available = available
    concierge._apply_changes()
    assert slow.calls == 3  # nor one that a failed restart did not bring about

    def full(*_: Any, **__: Any) -> Any:
        raise OSError("no space")

    concierge.setting_changed("concierge.model", "opus")
    monkeypatch.setattr(hub.app.state.sessions, "start_concierge", full)
    with pytest.raises(OSError, match="no space"):
        concierge.restart(concierge.session_id)
    monkeypatch.setattr(hub.app.state.sessions, "start_concierge", slow)
    concierge._apply_changes()
    assert slow.calls == 4  # whatever stopped it


def test_a_changed_setting_and_a_press_are_one_restart(hub: Assistant) -> None:
    concierge, old = hub.app.state.concierge, hub.sid
    concierge.setting_changed("concierge.model", "opus")
    new = restart(hub)[1]["session_id"]
    concierge._apply_changes()
    assert concierge.session_id == new != old  # it has the setting already

    concierge.setting_changed("concierge.model", "sonnet")
    concierge._apply_changes()
    newer = concierge.session_id
    assert newer != new and restart(hub, new) == (200, {"session_id": newer})


def test_off_or_none_running_is_said(hub: Assistant) -> None:
    concierge, wanted = hub.app.state.concierge, hub.app.state.concierge.wanted
    concierge.wanted = lambda: False
    status, told = restart(hub)
    assert status == 409 and "is off" in told["detail"]
    concierge.wanted = wanted
    hub.app.state.sessions.forget(hub.sid)
    status, told = restart(hub)
    assert status == 409 and "none runs" in told["detail"]
    assert rows(hub, "concierge_restart") == []


def test_only_a_device_restarts_it(hub: Assistant) -> None:
    assert hub.client.post(URL, json={"session_id": hub.sid}).status_code == 401
    bearer = {"Authorization": f"Bearer {hub.token}"}
    assert hub.client.post(URL, headers=bearer, json={"session_id": hub.sid}).status_code == 401
    tools = [t["name"] for t in hub.rpc("tools/list")["result"]["tools"]]
    assert not any("restart" in name for name in tools)
    assert hub.app.state.concierge.session_id == hub.sid


def test_one_that_does_not_start_leaves_the_one_before_and_says_why(hub: Assistant) -> None:
    concierge, tid = hub.app.state.concierge, hub.makes(every=10)
    concierge.starts.available = lambda _runtime: False
    told: list[tuple[str, str]] = []
    concierge.starts.not_started = lambda sid, text: told.append((sid, text))
    status, answer = restart(hub)
    assert status == 409 and "the one before runs on" in answer["detail"]
    assert concierge.session_id == hub.sid and concierge.state.handing == []
    action = hub.get(tid).action
    assert isinstance(action, DeliverAction) and action.to == hub.sid
    assert rows(hub, "concierge_restart") == []
    assert told == []  # the owner reads it where they pressed


def test_a_changed_setting_it_does_not_start_with_reaches_the_owner_once(hub: Assistant) -> None:
    concierge = hub.app.state.concierge
    available, pushed = concierge.starts.available, hub.app.state.bus
    told: list[tuple[str, Any]] = []
    publish = pushed.publish
    pushed.publish = lambda topic, payload: (told.append((topic, payload)), publish(topic, payload))

    def heard() -> list[Any]:
        return [p for t, p in told if t == f"undelivered:{hub.sid}"]

    concierge.starts.available = lambda _runtime: False
    for _ in range(3):  # an upgrade is tried again every half minute
        assert not concierge.starts.relaunch("a settings change")
    assert len(heard()) == 1
    title, body = heard()[0]
    assert title == "Concierge not restarted" and body.startswith(
        "The one before runs on. It could not be started again for a settings change: "
    )
    concierge.starts.available = available
    assert concierge.starts.relaunch("a settings change")
    hub.sid, concierge.starts.available = concierge.session_id, lambda _runtime: False
    assert not concierge.starts.relaunch("a settings change")
    assert len(heard()) == 1  # of the new one's session: told again after one that worked


def test_the_owners_outside_triggers_go_on_with_the_new_one(hub: Assistant) -> None:
    """Over a change of model, and over a restart: approved as they were, and the next event arrives there."""
    concierge, app = hub.app.state.concierge, hub.app
    body = {"name": "mail", "instruction": "Read it", "action": {"kind": "deliver", "to": hub.sid}}
    made = hub.client.post("/v1/triggers", headers=hub.auth, json=body).json()
    tid, secret = made["trigger"]["id"], made["secret"]
    paused = {**body, "name": "paused", "enabled": False}
    still = hub.client.post("/v1/triggers", headers=hub.auth, json=paused).json()["trigger"]["id"]
    approval = hub.get(tid).approval

    def arrives(n: int) -> None:
        fired = hub.client.post(
            f"/v1/triggers/{tid}/fire", headers={"X-Muxtower-Trigger-Secret": secret}, json={"n": n}
        )
        assert (fired.json()["outcome"], fired.json()["target"]) == ("delivered", concierge.session_id)
        for trigger in (tid, still):
            action = hub.get(trigger).action
            assert isinstance(action, DeliverAction) and action.to == concierge.session_id
        assert hub.get(tid).approval == approval and approval.state == "approved"
        assert hub.get(still).enabled is False

    concierge.settings.model = "opus"
    concierge.setting_changed("concierge.model", "opus")
    concierge._apply_changes()
    assert concierge.session_id != hub.sid
    arrives(1)
    before = concierge.session_id
    assert restart(hub, before)[0] == 200 and concierge.session_id != before
    arrives(2)
    assert app.state.triggers.asks(before) == []
