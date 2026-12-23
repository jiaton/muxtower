"""A real pane closed under a program that ignores the hangup, on a throwaway tmux server."""

import os
import shutil
import signal
import subprocess
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.app import create_app
from muxtower.config import load_settings
from muxtower.infra import procfs
from muxtower.sessions.left_running import AgentProcess
from muxtower.sessions.models import CreateSession
from tests.integration.test_real_tmux import _drop

# ruff: noqa: S603, S607 - tests call the tmux on PATH with fixed argv
pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not installed")


def _until(true: Callable[[], object]) -> None:
    deadline = time.monotonic() + 10
    while not true():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def _app(tmp_path: Path, socket: str, agent: Path) -> FastAPI:
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    (runtimes / "stand-in.toml").write_text(f'name = "stand-in"\nbinary = "{agent}"\n[stop]\ngrace_seconds = 1\n')
    settings = load_settings(
        config_file=tmp_path / "none.toml",
        env={},
        overrides={
            "state_dir": tmp_path / "state",
            "config_dir": tmp_path / "config",
            "tmux_socket": socket,
            "adopt_sockets": [],
            "serve_ui": False,
        },
    )
    return create_app(settings, run_loops=False)


@pytest.mark.parametrize("lets_go", [False, True], ids=["ignores the hangup", "lets go of the terminal"])
def test_a_real_agent_outlives_its_pane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lets_go: bool) -> None:
    monkeypatch.setattr("muxtower.infra.reaper.process_mark", procfs.process_mark)
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    agent, ready = tmp_path / "stand-in", tmp_path / "ready"
    away = "sleep 3\nexec sleep 60 </dev/null >/dev/null 2>&1" if lets_go else "exec sleep 60"
    agent.write_text(f"#!/bin/sh\ntrap '' HUP\necho $$ > '{ready}'\n{away}\n")
    agent.chmod(0o755)
    app = _app(tmp_path, socket, agent)
    sessions, monitor = app.state.sessions, app.state.monitor
    process = None
    try:
        subprocess.run(["tmux", "-L", socket, "-f", "/dev/null", "new-session", "-d", "-s", "keep", "sleep 60"])
        sid = sessions.create(CreateSession(runtime="stand-in", cwd=str(tmp_path), name="Plan the launch")).id
        _until(ready.exists)
        monitor.tick()
        process = AgentProcess.load(sessions.repo.get(sid).agent_process)
        assert process is not None and process.pid == int(ready.read_text())
        if lets_go:
            time.sleep(3.5)
        else:
            subprocess.run(["tmux", "-L", socket, "kill-session", "-t", sessions.repo.get(sid).tmux_session])
        for _ in range(3):
            monitor.tick()
        assert sessions.left.runs(sessions.repo.get(sid)) == process
        pane = sessions.tmux.pane_info(sessions.repo.get(sid).pane)
        # tmux 3.8 leaves a pane whose program let go of it open: then its terminal is not closed.
        assert sessions.get(sid).terminal_closed is (pane is None or pane.dead)
        if pane is None or pane.dead:
            app.state.archiver.archive(sid)
            _until(lambda: procfs.process_mark(process.pid) != process.mark)
            assert sessions.repo.get(sid) is None
    finally:
        if process is not None and procfs.process_mark(process.pid) == process.mark:
            os.kill(process.pid, signal.SIGKILL)
        _drop(socket)


def test_archiving_ends_a_real_agent_that_ignores_the_hangup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("muxtower.infra.reaper.process_mark", procfs.process_mark)
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    agent, ready = tmp_path / "stand-in", tmp_path / "ready"
    agent.write_text(f"#!/bin/sh\ntrap '' HUP TERM\necho $$ > '{ready}'\nexec sleep 60\n")
    agent.chmod(0o755)
    app = _app(tmp_path, socket, agent)
    sessions = app.state.sessions
    process = None
    try:
        sid = sessions.create(CreateSession(runtime="stand-in", cwd=str(tmp_path), name="Plan the launch")).id
        _until(ready.exists)
        app.state.monitor.tick()
        process = AgentProcess.load(sessions.repo.get(sid).agent_process)
        assert process is not None and process.pid == int(ready.read_text())
        app.state.archiver.archive(sid)
        assert sessions.repo.get(sid) is None
        assert procfs.process_mark(process.pid) == process.mark and sessions.repo.endings()  # it has its grace
        _until(lambda: procfs.process_mark(process.pid) != process.mark)
        _until(lambda: not sessions.repo.endings())
    finally:
        if process is not None and procfs.process_mark(process.pid) == process.mark:
            os.kill(process.pid, signal.SIGKILL)
        _drop(socket)
