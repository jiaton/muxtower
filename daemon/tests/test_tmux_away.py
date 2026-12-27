"""tmux gone from the machine for a while (uninstalled, or being upgraded) as the daemon runs: the monitor says so once
and leaves every session as it was, until tmux is there again; what is sent meanwhile is refused in plain words, and
what waited to go in still waits. Made-up data only."""

import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.infra.tmux import TmuxCli, TmuxError
from muxtower.sessions.models import CreateSession
from tests import screens
from tests.fakes import FakeTmux

GONE = "tmux is not installed or cannot be found. Install it: "


@pytest.fixture
def away(tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> FakeTmux:
    """A tmux that fails, as the real one does, while it is `missing`."""
    for name in ("list_panes", "capture_sized", "capture", "server_id", "pane_info", "finds"):
        real = getattr(tmux, name)

        def run(*args: Any, real: Any = real, **kw: Any) -> Any:
            if "tmux" in tmux.missing:
                TmuxCli("no-such-tmux").list_panes("default")  # raises, in the real one's words
            return real(*args, **kw)

        monkeypatch.setattr(tmux, name, run)
    return tmux


def _said(caplog: pytest.LogCaptureFixture) -> list[str]:
    said = [r.getMessage() for r in caplog.records if "tmux" in r.getMessage()]
    caplog.clear()
    return said


def test_sessions_stay_as_they_were_and_nothing_is_told(
    app: FastAPI, client: TestClient, auth: dict[str, str], away: FakeTmux, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="started"))
    away.add_pane("default", "work", "claude").screen = screens.PERMISSION
    monitor = app.state.monitor
    monitor.tick()

    def listed() -> Any:
        return client.get("/v1/sessions", headers=auth).json()

    before = listed()
    assert sorted(s["name"] for s in before) == ["started", "work"]
    pushed: list[Any] = []
    monkeypatch.setattr(app.state.push, "_to_all", lambda *a, **kw: pushed.append(a))
    caplog.set_level(logging.INFO, logger="muxtower")
    for _ in range(2):
        away.missing.add("tmux")
        for _ in range(5):
            result = monitor.tick()
            assert (result.sessions_changed, result.attention, result.screens) == (False, [], {})
        assert listed() == before
        [gone] = _said(caplog)
        assert "tmux is not there" in gone
        away.missing.clear()
        for _ in range(3):
            assert monitor.tick().attention == []
        assert listed() == before
        [back] = _said(caplog)
        assert "tmux is there again" in back
    assert pushed == [] and app.state.inbox.inbox().items == []


def test_tmux_failing_while_it_is_there_is_an_error_as_before(app: FastAPI, away: FakeTmux) -> None:
    def refuse(_socket: str) -> Any:
        raise TmuxError("tmux list-panes: no answer in 5 s")

    away.list_panes = refuse  # type: ignore[method-assign]
    with pytest.raises(TmuxError):
        app.state.monitor.tick()


def _sessions(client: TestClient, auth: dict[str, str]) -> dict[str, Any]:
    return {s["tmux_session"]: s for s in client.get("/v1/sessions", headers=auth).json()}


def test_a_message_and_an_answer_are_refused_in_plain_words(
    app: FastAPI, client: TestClient, auth: dict[str, str], away: FakeTmux
) -> None:
    resting, asking = away.add_pane("default", "resting", "claude"), away.add_pane("default", "asking", "claude")
    resting.screen, asking.screen = screens.IDLE_BOX, screens.PERMISSION
    app.state.monitor.tick()
    before = _sessions(client, auth)
    away.missing.add("tmux")
    for name, what, body in (("resting", "input", {"text": "hello", "enter": True}), ("asking", "approve", {})):
        refused = client.post(f"/v1/sessions/{before[name]['id']}/{what}", headers=auth, json=body)
        assert refused.status_code == 503, what
        assert refused.json()["detail"].startswith(GONE), what
    assert _sessions(client, auth) == before
    away.missing.clear()
    app.state.monitor.tick()
    assert (resting.sent, asking.sent) == ([], [])  # nothing of it was kept to go in later


def test_what_waited_to_go_in_still_waits_and_goes_in_once(
    app: FastAPI, client: TestClient, auth: dict[str, str], away: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    resting, asking = away.add_pane("default", "resting", "claude"), away.add_pane("default", "asking", "claude")
    resting.screen, asking.screen = screens.IDLE_BOX, screens.PERMISSION
    monitor, tasks = app.state.monitor, app.state.team_tasks
    monitor.tick()
    ids = {name: s["id"] for name, s in _sessions(client, auth).items()}
    held = client.post(f"/v1/sessions/{ids['asking']}/input", headers=auth, json={"text": "held", "enter": True})
    assert held.status_code == 202
    told: list[Any] = []
    monkeypatch.setattr(app.state.push, "_to_all", lambda *a, **kw: told.append(a))
    monkeypatch.setattr(tasks, "undelivered", lambda *a: told.append(a))
    away.missing.add("tmux")
    asking.screen = screens.IDLE_BOX
    tasks.send(None, "phone", ids["resting"], "made-up work", wait=False)
    for _ in range(3):
        monitor.tick()
        tasks.deliver()
    [task] = tasks.repo.held()
    assert (task.status, task.held_reason, told) == ("held", None, [])
    assert len(_sessions(client, auth)["asking"]["held_inputs"]) == 1
    assert (resting.sent, asking.sent) == ([], [])
    away.missing.clear()
    for _ in range(2):
        monitor.tick()
        tasks.deliver()
    assert tasks.repo.held() == [] and told == []
    assert [what for kind, what in asking.sent if kind == "text"] == ["held"]
    assert len([what for kind, what in resting.sent if kind == "text" and "made-up work" in what]) == 1


def test_only_a_tmux_that_cannot_be_found_is_said_to_be_missing(tmp_path: Path) -> None:
    def said(binary: Path | str, **kw: Any) -> str:
        with pytest.raises(TmuxError) as failed:
            TmuxCli(str(binary))._run("default", "list-panes", **kw)
        return str(failed.value)

    assert said("no-such-tmux").startswith(GONE)
    there = tmp_path / "tmux"
    there.write_text("#!/bin/sh\necho 'server exited unexpectedly' >&2\nexit 1\n")
    there.chmod(0o755)
    assert said(there) == "server exited unexpectedly"
    assert "no-such-wrapper" in said(there, within=["no-such-wrapper"])  # what it is started with is missing, not tmux
    there.write_text("#!/no/such/interpreter\n")
    assert said(there).startswith("tmux list-panes: ")
