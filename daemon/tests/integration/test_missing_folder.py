"""An archived session whose folder is gone, started again with a real tmux while the daemon cannot tell (no git, or a
git that does not answer): refused, no agent started anywhere (tmux alone starts it in the home folder), and still under
Archived."""

import os
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from functools import partial
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.app import create_app
from muxtower.config import load_settings
from muxtower.errors import Conflict
from muxtower.infra import bounded
from muxtower.sessions.models import CreateSession
from tests.integration.test_real_tmux import _drop

# ruff: noqa: S603, S607 - tests call the tmux on PATH with fixed argv
pytestmark = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not installed")

AGENT = '#!/bin/sh\necho "$PWD" >> {ran}\nexec sleep 60\n'


@pytest.fixture
def ran(tmp_path: Path) -> Path:
    return tmp_path / "ran"  # the folder of each agent that started


@pytest.fixture
def app(tmp_path: Path, ran: Path) -> Iterator[FastAPI]:
    socket = f"mxt-test-{uuid.uuid4().hex[:8]}"
    agent = tmp_path / "made-up-agent"
    agent.write_text(AGENT.format(ran=ran))
    agent.chmod(0o755)
    runtimes = tmp_path / "config" / "runtimes"
    runtimes.mkdir(parents=True)
    (runtimes / "made-up.toml").write_text(f'name = "made-up"\nbinary = "{agent}"\nresume = ["--resume"]\n')
    overrides = {"state_dir": tmp_path / "state", "config_dir": tmp_path / "config", "tmux_socket": socket,
                 "adopt_sockets": [], "serve_ui": False}  # fmt: skip
    yield create_app(load_settings(config_file=tmp_path / "none.toml", env={}, overrides=overrides), run_loops=False)
    _drop(socket)


@pytest.fixture(params=["no git", "a git that does not answer"])
def untold(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin = tmp_path / "bin"
    bin.mkdir()
    if request.param == "no git":
        for name in ("sh", "sleep", "tmux"):
            (bin / name).symlink_to(shutil.which(name) or "")
        monkeypatch.setenv("PATH", str(bin))
        assert shutil.which("git") is None
    else:
        (bin / "git").write_text("#!/bin/sh\nexec sleep 30\n")
        (bin / "git").chmod(0o755)
        monkeypatch.setenv("PATH", f"{bin}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setattr(bounded, "SECONDS", 0.5)


def _until(what: str, true: object) -> None:
    deadline = time.monotonic() + 10
    while not true():  # type: ignore[operator]
        assert time.monotonic() < deadline, what
        time.sleep(0.05)


def _archived(app: FastAPI, folder: Path, ran: Path) -> str:
    """One that ran in `folder`, archived; the folder is gone since, and nothing is known of it."""
    folder.mkdir()
    made = app.state.sessions.create(CreateSession(runtime="made-up", cwd=str(folder), name="api"))
    _until("the agent never started", lambda: ran.exists() and ran.read_text())
    assert ran.read_text() == f"{folder}\n"
    record = app.state.sessions.repo.get(made.id)
    record.agent_id = "0f0e0d0c-0000-4000-8000-00000000abcd"
    app.state.sessions.repo.upsert(record)
    app.state.archiver.archive(made.id)
    ran.unlink()
    folder.rmdir()
    app.state.teams.checkouts._known.clear()
    return str(made.id)


def _listed(app: FastAPI, session_id: str) -> list[object]:
    return [bool(s.archived_at) for s in app.state.directory.list() if s.id == session_id]


@pytest.mark.usefixtures("untold")
def test_it_is_refused_and_stays_under_archived(app: FastAPI, tmp_path: Path, ran: Path) -> None:
    folder = tmp_path / "shop"
    sid = _archived(app, folder, ran)
    recovery = app.state.sessions.ended_early.__self__
    with pytest.raises(Conflict) as refused:
        recovery.resume(sid)
    assert str(refused.value) == f"its folder {folder} is gone: pick another"
    assert not ran.exists() and _listed(app, sid) == [True]
    assert app.state.sessions.tmux.list_panes(app.state.settings.tmux_socket) == []
    folder.mkdir()  # back again, so it starts there
    assert recovery.resume(sid).id == sid
    _until("the agent never started", ran.exists)
    _until("it said nothing", ran.read_text)
    assert ran.read_text() == f"{folder}\n" and _listed(app, sid) == [False]


@pytest.mark.usefixtures("untold")
def test_refused_later_than_the_start_is_watched_it_is_put_back(app: FastAPI, tmp_path: Path, ran: Path) -> None:
    """A folder that hangs first: the start is taken for one that went well, and the pane then ends."""
    sid = _archived(app, tmp_path / "shop", ran)
    tmux = app.state.sessions.tmux
    tmux.started = partial(tmux.started, seconds=0.0)
    recovery = app.state.sessions.ended_early.__self__
    try:
        recovery.resume(sid)
    except Conflict:
        pytest.skip("the wrapper was done before the start was looked at")

    def back() -> bool:
        app.state.monitor.tick()
        return _listed(app, sid) == [True]

    _until("not back under Archived", back)
    assert not ran.exists()


def test_tmux_alone_starts_it_in_the_home_folder(app: FastAPI, tmp_path: Path, ran: Path) -> None:
    """Why the wrapper goes into the folder itself. Fails when tmux itself refuses: then that is no longer needed."""
    socket = app.state.settings.tmux_socket
    argv = ["tmux", "-L", socket, "new-session", "-d", "-c", str(tmp_path / "gone"), str(tmp_path / "made-up-agent")]
    assert subprocess.run(argv, capture_output=True).returncode == 0
    _until("the agent never started", lambda: ran.exists() and ran.read_text())
    assert ran.read_text() != f"{tmp_path / 'gone'}\n"
