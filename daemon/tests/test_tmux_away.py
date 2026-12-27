"""tmux gone from the machine for a while (uninstalled, or being upgraded) as the daemon runs: the monitor says so once
and leaves every session as it was, until tmux is there again. Made-up data only."""

import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.infra.tmux import TmuxError
from muxtower.sessions.models import CreateSession
from tests import screens
from tests.fakes import FakeTmux


@pytest.fixture
def away(tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> FakeTmux:
    """A tmux that fails, as the real one does, while it is `missing`."""
    for name in ("list_panes", "capture_sized", "capture", "server_id", "pane_info", "finds"):
        real = getattr(tmux, name)

        def run(*args: Any, real: Any = real, **kw: Any) -> Any:
            if "tmux" in tmux.missing:
                raise TmuxError("tmux: [Errno 2] No such file or directory: 'tmux'")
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
