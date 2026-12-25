"""An update cut off half way (`updates/putback.py`): the old version is back before anything of the new one runs. The
environments are folders in tmp_path with made-up versions; processes that write into them are real ones."""

import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import textwrap
import time
import urllib.request
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

import muxtower
from muxtower.errors import Conflict
from muxtower.infra.db import Database
from muxtower.updates import putback
from muxtower.updates import runner as runner_module
from muxtower.updates.models import RunState, UpdateRun
from muxtower.updates.repository import SqliteRunStore
from muxtower.updates.runner import Runner, recovery, run_command
from tests.test_hub_update import NEW, OLD, WHEEL, Fakes, Machine, _installer
from tests.test_update_check import NOW, Clock

SRC = Path(muxtower.__file__).resolve().parents[1]


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "db.sqlite")
    database.migrate()
    return database


def until(true: Callable[[], Any], what: str, seconds: float = 20.0) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := true():
            return found
        time.sleep(0.05)
    raise AssertionError(f"never: {what}")


class Cut:
    """An environment whose update was cut off: the new files are in (half of them), the old ones whole in the run's
    folder, and the daemon that did it is gone."""

    def __init__(self, tmp_path: Path) -> None:
        self.env, self.work = tmp_path / "venvs" / "muxtower", tmp_path / "state" / "update" / "abc"
        for folder, said in ((self.env, "half new"), (self.work / "snapshot", OLD)):
            folder.mkdir(parents=True)
            (folder / "version").write_text(said)
        putback.begin(self.work, self.env, OLD, NEW)
        putback.changing(self.work)
        self.mark(daemon={"pid": 2**22 + 5, "start": "0"})
        self.execs: list[list[str]] = []
        self.slept: list[tuple[float, str]] = []  # before it gives up, and what was said by then
        self.said: Callable[[], str] = lambda: ""

    def mark(self, **over: Any) -> None:
        marker = putback.read(self.work)
        assert marker is not None
        putback.write(self.work, {**marker, **over})

    def state(self) -> str:
        return str((putback.read(self.work) or {})["state"])

    def start(self, wait: float = 5.0) -> None:
        putback.at_start(
            ["muxtower", "serve", "--port", "1"], prefix=str(self.env), exec_=lambda argv: self.execs.append(argv),
            wait=wait, grace=1.0, sleep=lambda seconds: self.slept.append((seconds, self.said())),
        )  # fmt: skip

    def version(self) -> str:
        return (self.env / "version").read_text()


@pytest.fixture
def cut(tmp_path: Path) -> Cut:
    return Cut(tmp_path)


# --- M1: before the database ----------------------------------------------------------------------------------------


def test_a_daemon_killed_with_the_new_files_in_is_back_on_the_old_ones_and_their_migration_never_ran(
    tmp_path: Path,
) -> None:
    """For real: `muxtower serve` from an environment of its own, whose new files bring a migration."""
    env = tmp_path / "venvs" / "muxtower"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(env)], check=True, timeout=60)  # noqa: S603
    [site] = env.glob("lib/python*/site-packages")
    shutil.copytree(SRC / "muxtower", site / "muxtower", ignore=shutil.ignore_patterns("__pycache__", "web"))
    (site / "deps.pth").write_text("\n".join(p for p in sys.path if p.endswith("site-packages")) + "\n")
    state = tmp_path / "state"
    work = state / "update" / "abc"
    work.mkdir(parents=True)
    shutil.copytree(env, work / "snapshot", symlinks=True)
    made_up = site / "muxtower" / "infra" / "migrations" / "999_made_up.sql"
    made_up.write_text("CREATE TABLE made_up (id INTEGER);\n")
    (work / "marker.json").write_text(json.dumps({
        "id": "abc", "state": "installing", "prefix": str(env), "from": OLD, "version": NEW, "boot": None,
        "daemon": None, "step": None,
    }))  # fmt: skip
    (env / ".muxtower-update").write_text(str(work))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    home = tmp_path / "home"
    home.mkdir()
    clean = {
        "HOME": str(home), "PATH": "/usr/bin:/bin", "MUXTOWER_STATE_DIR": str(state), "TMUX_TMPDIR": str(home),
        "XDG_CONFIG_HOME": str(home / "c"), "LANG": "C.UTF-8",
    }  # fmt: skip
    with (tmp_path / "out").open("w") as out:
        daemon = subprocess.Popen(  # noqa: S603
            [str(env / "bin" / "python"), "-m", "muxtower", "serve", "--port", str(port)],
            env=clean, cwd=home, stdout=out, stderr=out,
        )  # fmt: skip
    try:

        def answers() -> bool:
            assert daemon.poll() is None, (tmp_path / "out").read_text()[-2000:]
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/health", timeout=1) as r:  # noqa: S310
                    return bool(r.status == 200)
            except OSError:
                return False

        until(answers, "the daemon answers", 45)
    finally:
        daemon.terminate()
        daemon.wait(20)
    assert not made_up.exists() and not (env / ".muxtower-update").exists()
    with sqlite3.connect(state / "muxtower.db") as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'update_run'").fetchone()
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'made_up'").fetchone()
    assert (tmp_path / "out").read_text().count(f"{OLD} is back") == 1


def test_it_puts_the_old_version_back_then_starts_again_once(cut: Cut) -> None:
    cut.start()
    assert cut.version() == OLD and cut.state() == "rolled_back" and len(cut.execs) == 1
    assert cut.execs[0][-3:] == ["serve", "--port", "1"]
    cut.start()  # the one started again
    assert len(cut.execs) == 1 and cut.version() == OLD


def test_nothing_heavy_is_loaded_before_it() -> None:
    script = (
        "import sys\nimport muxtower.__main__\n"
        "heavy = ('pydantic', 'fastapi', 'uvicorn', 'muxtower.config', 'muxtower.cli.main')\n"
        "print([m for m in heavy if m in sys.modules])"
    )
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, env=env, timeout=30)  # noqa: S603
    assert done.stdout.strip() == "[]", done.stderr
    project = (SRC.parent / "pyproject.toml").read_text()
    assert 'muxtower = "muxtower.__main__:main"' in project  # the command itself: not past it, through cli.main


def test_only_serve_puts_it_back(cut: Cut) -> None:
    putback.at_start(["muxtower", "--version"], prefix=str(cut.env), exec_=cut.execs.append)
    assert cut.version() == "half new" and cut.execs == []


def test_an_installed_and_checked_version_stays(cut: Cut) -> None:
    putback.installed(cut.work)
    cut.start()
    assert cut.version() == "half new" and cut.execs == [] and cut.state() == "installed"


def test_a_second_daemon_never_touches_an_update_under_way(cut: Cut, capsys: pytest.CaptureFixture[str]) -> None:
    other = subprocess.Popen(["sleep", "30"])  # noqa: S603, S607 - stands in for the daemon that updates
    try:
        cut.mark(daemon=putback.identity(other.pid))
        with pytest.raises(SystemExit) as stopped:
            cut.start()
        assert stopped.value.code == 1 and "being updated" in capsys.readouterr().err
        assert cut.version() == "half new" and cut.execs == []
    finally:
        other.kill()
        other.wait()


def _enough_apart(cut: Cut) -> None:
    """Our own systemd unit gives up for good after StartLimitBurst starts in StartLimitIntervalSec."""
    unit = (SRC / "muxtower" / "cli" / "setup" / "units.py").read_text()
    limit = {
        k: int(v) for k, v in re.findall(r"^(StartLimitIntervalSec|StartLimitBurst|RestartSec)=(\d+)$", unit, re.M)
    }
    [(seconds, _)] = cut.slept
    assert (limit["StartLimitBurst"] - 1) * (seconds + limit["RestartSec"]) >= limit["StartLimitIntervalSec"]


def test_when_it_cannot_put_it_back_it_says_so_and_waits_so_that_its_service_goes_on_trying(
    cut: Cut, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: Any) -> None:
        raise OSError("no space left on device")

    cut.said = lambda: capsys.readouterr().err
    monkeypatch.setattr(putback, "restore", full)
    with pytest.raises(SystemExit):
        cut.start()
    _enough_apart(cut)
    assert "no space left" in cut.slept[0][1] and recovery(cut.env, cut.work) in cut.slept[0][1]


def test_beside_a_daemon_that_updates_it_waits_the_same(cut: Cut, capsys: pytest.CaptureFixture[str]) -> None:
    cut.said = lambda: capsys.readouterr().err
    other = subprocess.Popen(["sleep", "30"])  # noqa: S603, S607
    try:
        cut.mark(daemon=putback.identity(other.pid))
        with pytest.raises(SystemExit):
            cut.start()
    finally:
        other.kill()
        other.wait()
    _enough_apart(cut)
    assert "being updated" in cut.slept[0][1]


def test_with_its_marker_unreadable_it_does_not_start_on_the_half_changed_files(
    cut: Cut, capsys: pytest.CaptureFixture[str]
) -> None:
    (cut.work / "marker.json").write_text("{ half")
    with pytest.raises(SystemExit):
        cut.start()
    said = capsys.readouterr().err
    assert recovery(cut.env, cut.work) in said and "no copy" not in said
    assert cut.version() == "half new" and cut.execs == [] and (cut.env / putback.POINTER).exists()


def _disk_full_for_the_note(monkeypatch: pytest.MonkeyPatch) -> None:
    def full(_work: Path) -> None:
        raise OSError("no space left on device")

    monkeypatch.setattr(putback, "rolled_back", full)


def test_back_at_start_but_not_noted_it_starts_all_the_same(cut: Cut, monkeypatch: pytest.MonkeyPatch) -> None:
    _disk_full_for_the_note(monkeypatch)
    cut.start()
    assert cut.version() == OLD and len(cut.execs) == 1


def test_back_in_the_run_but_not_noted_it_is_said_to_be_back(
    db: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    m = Machine(tmp_path)
    m.fail["install"] = (1, "ERROR: made up")
    hub = _installer(db, tmp_path, Fakes(), Clock())
    hub.install, hub.runner = m.install, m.runner()
    _disk_full_for_the_note(monkeypatch)
    hub.start(NEW, "phone")
    run = hub.run()
    assert m.version() == OLD and run and run.rolled_back
    assert run.error and "made up" in run.error and "unexpected" not in run.error


def test_with_no_copy_left_it_starts_as_it_is(cut: Cut) -> None:
    shutil.rmtree(cut.work / "snapshot")
    cut.start()
    assert cut.version() == "half new" and cut.execs == [] and not (cut.env / putback.POINTER).exists()


@pytest.mark.parametrize(
    ("marked", "gone", "installed", "state", "rolled_back"),
    [
        ("rolled_back", True, OLD, RunState.FAILED, True),
        ("installing", True, OLD, RunState.FAILED, True),  # put back, and cut off before it could say so
        ("copying", False, OLD, RunState.FAILED, False),
        ("installed", False, NEW, RunState.DONE, False),  # cut off between the check and the restart
    ],
)
def test_the_next_start_says_in_the_run_what_the_marker_says(
    db: Any, tmp_path: Path, marked: str, gone: bool, installed: str, state: RunState, rolled_back: bool
) -> None:
    work = tmp_path / "update" / "abc"
    (work / "snapshot").mkdir(parents=True)
    (tmp_path / "env").mkdir()
    putback.begin(work, tmp_path / "env", OLD, NEW)
    putback.write(work, {**(putback.read(work) or {}), "state": marked})
    if gone:
        shutil.rmtree(work / "snapshot")
    SqliteRunStore(db).save(
        UpdateRun(id="abc", version=NEW, from_version=OLD, state=RunState.VERIFYING, started_at=NOW, by="phone")
    )
    hub = _installer(db, tmp_path, Fakes(), Clock(), installed=installed)
    hub.settle()
    run = hub.run()
    assert run and (run.state, run.rolled_back) == (state, rolled_back)


# --- A2: a half copy ------------------------------------------------------------------------------------------------


def test_a_copy_cut_off_is_never_taken_for_a_whole_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Killed(BaseException):
        pass

    def half(_src: Path, dst: Path, **_: Any) -> None:
        Path(dst).mkdir()
        raise Killed

    m = Machine(tmp_path)
    monkeypatch.setattr(runner_module.shutil, "copytree", half)
    with pytest.raises(Killed):
        m.perform(m.runner())
    assert not (m.work / "snapshot").exists() and not (m.prefix / putback.POINTER).exists()
    execs: list[list[str]] = []
    putback.at_start(["muxtower", "serve"], prefix=str(m.prefix), exec_=execs.append)
    assert m.version() == OLD and execs == []


def test_the_pointer_is_a_whole_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "work").mkdir()
    (tmp_path / "env").mkdir()
    monkeypatch.chdir(tmp_path)
    putback.begin(Path("work"), tmp_path / "env", OLD, NEW)
    putback.changing(Path("work"))
    assert putback.pointed(tmp_path / "env") == tmp_path / "work"


def test_the_pointer_is_there_while_the_environment_changes_and_only_then(tmp_path: Path) -> None:
    m, seen = Machine(tmp_path), []
    real = m.run

    def run(argv: list[str], *rest: Any) -> tuple[int, str]:
        done = real(argv, *rest)
        seen.append((m.ran[-1], (m.prefix / putback.POINTER).exists()))
        return done

    m.run = run  # type: ignore[method-assign]
    outcome, _ = m.perform(m.runner())
    assert outcome.error is None and not (m.prefix / putback.POINTER).exists()
    assert seen == [("check", False), ("fetch", False), ("install", True), ("verify", True), ("cli", True),
                    ("check", True)]  # fmt: skip
    assert (putback.read(m.work) or {})["state"] == "installed"


# --- M2: what still writes ------------------------------------------------------------------------------------------

WRITER = "import os,sys,time\nfor n in range({n}):\n open({path!r}, 'w').write('still written'); time.sleep(0.1)\n"


def _orphan(cut: Cut, seconds: float) -> dict[str, Any]:
    """An install whose daemon is killed: a tool that starts its own pip, with no descriptor passed on."""
    pip = WRITER.format(n=int(seconds * 10), path=str(cut.env / "version"))
    tool = (
        f"import subprocess,sys\np = subprocess.Popen([sys.executable, '-c', {pip!r}], close_fds=True, "
        f"stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\np.wait()\n"
    )
    daemon = textwrap.dedent(f"""
        import sys
        from pathlib import Path
        from muxtower.updates.runner import run_command
        run_command([sys.executable, "-c", {tool!r}], {{}}, 60, Path({str(cut.work)!r}))
        import time; time.sleep(60)
    """)
    script = cut.work.parent / "daemon.py"
    script.write_text(daemon)
    process = subprocess.Popen([sys.executable, str(script)], env={**os.environ, "PYTHONPATH": str(SRC)})  # noqa: S603
    until(lambda: cut.version() == "still written", "pip writes")
    step = (putback.read(cut.work) or {})["step"]
    process.send_signal(signal.SIGKILL)
    process.wait()
    return step or {}


def test_it_waits_for_an_install_still_writing_then_puts_the_old_version_back(cut: Cut) -> None:
    step = _orphan(cut, 2.0)
    assert putback.group_alive(step["pid"])
    cut.start(wait=20)
    assert not putback.group_alive(step["pid"])
    time.sleep(0.3)
    assert cut.version() == OLD and len(cut.execs) == 1


def test_one_that_never_ends_is_stopped_when_it_is_surely_ours(cut: Cut) -> None:
    step = _orphan(cut, 60)
    cut.start(wait=0.3)
    assert cut.version() == OLD and not putback.group_alive(step["pid"]) and len(cut.execs) == 1


@pytest.mark.skipif(not Path("/proc/self/environ").exists(), reason="only Linux shows a process's environment")
@pytest.mark.parametrize("ours", [True, False])
def test_with_its_leader_gone_it_is_known_by_the_run_s_name(cut: Cut, ours: bool) -> None:
    """pipx is gone, the pip it started writes on."""
    pip = WRITER.format(n=600, path=str(cut.env / "version"))
    script = f"import subprocess,sys; subprocess.Popen([sys.executable, '-c', {pip!r}])"
    env = {**os.environ, putback.RUN_ENV: "abc" if ours else "another"}
    leader = subprocess.Popen([sys.executable, "-c", script], env=env, start_new_session=True)  # noqa: S603
    step = putback.identity(leader.pid)
    leader.wait()
    try:
        until(lambda: cut.version() == "still written", "pip writes")
        cut.mark(step=step)
        if ours:
            cut.start(wait=0.3)
            assert cut.version() == OLD and not putback.group_alive(step["pid"]) and len(cut.execs) == 1
        else:
            with pytest.raises(SystemExit):
                cut.start(wait=0.3)
            assert putback.group_alive(step["pid"]) and cut.execs == [] and (cut.work / "snapshot").is_dir()
    finally:
        if putback.group_alive(step["pid"]):
            os.killpg(step["pid"], signal.SIGKILL)


def test_one_not_surely_ours_is_left_alone_and_nothing_is_put_back(
    cut: Cut, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    other = subprocess.Popen(["sh", "-c", "sleep 30 & sleep 30"], start_new_session=True)  # noqa: S603, S607
    try:
        cut.mark(step=putback.identity(other.pid))
        monkeypatch.setattr(putback, "surely_ours", lambda *_: False)
        with pytest.raises(SystemExit):
            cut.start(wait=0.2)
        assert other.poll() is None and cut.version() == "half new" and cut.execs == []
        said = capsys.readouterr().err
        assert "still running" in said and recovery(cut.env, cut.work) in said
    finally:
        os.killpg(other.pid, signal.SIGKILL)
        other.wait()


def test_a_process_number_used_again_is_nobody_of_ours(cut: Cut) -> None:
    other = subprocess.Popen(["sleep", "30"], start_new_session=True)  # noqa: S603, S607
    try:
        cut.mark(step={"pid": other.pid, "start": "another time"})
        cut.start(wait=5)
        assert other.poll() is None and cut.version() == OLD
    finally:
        other.kill()
        other.wait()


def test_a_step_whose_daemon_died_before_noting_it_down_never_runs(cut: Cut, monkeypatch: pytest.MonkeyPatch) -> None:
    class Killed(BaseException):
        pass

    started: list[Any] = []
    real = subprocess.Popen

    def popen(*args: Any, **kw: Any) -> Any:
        started.append(real(*args, **kw))
        return started[-1]

    def killed(*_: Any) -> None:
        raise Killed

    monkeypatch.setattr(runner_module.subprocess, "Popen", popen)
    monkeypatch.setattr(putback, "stepping", killed)
    with pytest.raises(Killed):
        run_command(["sh", "-c", f"echo written > {cut.env}/version"], {}, 10, cut.work)
    [step] = started
    if step.stdin and not step.stdin.closed:
        step.stdin.close()  # as the system does for a process that is gone
    step.wait(10)
    assert cut.version() == "half new"


# --- M3: cut off while putting it back ------------------------------------------------------------------------------


@pytest.mark.parametrize("same", [True, False], ids=["one file system", "two"])
@pytest.mark.parametrize("left", ["restore", "failed", "between the renames"])
def test_putting_it_back_can_be_done_again_wherever_it_was_cut_off(
    cut: Cut, monkeypatch: pytest.MonkeyPatch, same: bool, left: str
) -> None:
    monkeypatch.setattr(putback, "same_device", lambda _w, _p: same)
    staged = cut.env.with_name(cut.env.name + ".update-restore")
    aside = cut.work / "failed" if same else cut.env.with_name(cut.env.name + ".update-failed")
    if left == "restore":
        staged.mkdir()
        (staged / "half").write_text("")
    elif left == "failed":
        aside.mkdir()
        (aside / "version").write_text("half new, from before")
    else:
        cut.env.rename(aside)
        if not same:
            shutil.copytree(cut.work / "snapshot", staged)
    putback.restore(cut.env, cut.work)
    assert cut.version() == OLD and not staged.exists()
    assert sorted(p.name for p in cut.env.parent.iterdir()) == ["muxtower"] or same


@pytest.mark.parametrize("missing", [False, True])
def test_the_command_by_hand_works_with_and_without_the_environment(cut: Cut, missing: bool) -> None:
    if missing:
        cut.env.rename(cut.work / "failed")
    done = subprocess.run(["sh", "-c", recovery(cut.env, cut.work)], capture_output=True, text=True, timeout=20)  # noqa: S603, S607
    assert (done.returncode, done.stderr) == (0, "") and cut.version() == OLD


def test_what_is_left_beside_the_environment_goes_once_it_is_whole(db: Any, tmp_path: Path) -> None:
    hub = _installer(db, tmp_path, Fakes(), Clock())
    env = tmp_path / "venvs" / "muxtower"
    env.mkdir(parents=True)
    hub.install = type(hub.install)(hub.install.kind, [], prefix=str(env), python="")
    for name in ("muxtower.update-restore", "muxtower.update-failed"):
        (env.parent / name).mkdir()
    hub.settle()
    assert [p.name for p in env.parent.iterdir()] == ["muxtower"]


def test_the_only_whole_copy_is_kept_until_the_environment_is_whole_again(
    db: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Putting it back failed (a full disk): another update would copy the broken environment and drop this copy."""
    m, fakes, clock = Machine(tmp_path), Fakes(), Clock()
    m.fail["install"] = (1, "nope")
    hub = _installer(db, tmp_path, fakes, clock)
    hub.install, hub.runner = m.install, m.runner()

    def full(*_: Any) -> None:
        raise OSError("no space left on device")

    monkeypatch.setattr(putback, "restore", full)
    run = hub.start(NEW, "phone")
    copy = tmp_path / "update" / run.id / "snapshot" / "lib" / "muxtower.py"
    assert m.version() == "broken" and copy.read_text() == OLD
    clock.now += timedelta(days=2)
    with pytest.raises(Conflict, match="start muxtower again"):
        hub.start(NEW, "phone")
    hub.prune()
    assert copy.read_text() == OLD
    monkeypatch.undo()
    link = tmp_path / "by another path"
    link.symlink_to(tmp_path / "update")  # the same folder, said another way
    (m.prefix / putback.POINTER).write_text(str(link / run.id))
    hub.prune()
    assert copy.read_text() == OLD
    marker = putback.read(copy.parents[2]) or {}
    putback.write(copy.parents[2], {**marker, "daemon": None})
    putback.at_start(["muxtower", "serve"], prefix=str(m.prefix), exec_=lambda _argv: None)
    assert m.version() == OLD


# --- S2: an ordinary stop -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("at", ["fetch", "install", "verify", "check"])
def test_stopped_by_its_service_it_ends_the_step_puts_the_old_version_back_and_does_not_restart(
    db: Any, tmp_path: Path, at: str
) -> None:
    import threading

    m, fakes, reached = Machine(tmp_path), Fakes(), threading.Event()
    real = m.run

    def run(argv: list[str], extra: Any, timeout: float, cwd: Path) -> tuple[int, str]:
        done = real(argv, extra, timeout, cwd)
        if m.ran[-1] != at or (at == "check" and m.ran.count("check") < 2):
            return done
        reached.set()
        return run_command(["sleep", "30"], {}, 40, cwd)

    hub = _installer(db, tmp_path, fakes, Clock())
    hub.install, hub.runner = m.install, Runner(run=run, digests=m.runner().digests)
    threads: list[threading.Thread] = []

    def spawn(work: Callable[[], None]) -> None:
        threads.append(threading.Thread(target=work, daemon=True))
        threads[-1].start()

    hub.spawn = spawn
    hub.start(NEW, "phone")
    assert reached.wait(10)
    time.sleep(0.2)
    started = time.monotonic()
    hub.stop()
    assert time.monotonic() - started < 5
    threads[0].join(5)
    assert m.version() == OLD and fakes.restarts == 0 and not (m.prefix / putback.POINTER).exists()
    run_ = hub.run()
    assert run_ and run_.state == RunState.FAILED and run_.error == "the daemon stopped during the update"
    assert run_.rolled_back is (at != "fetch")


async def test_the_server_stops_the_update_before_it_waits_for_its_connections(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn

    from muxtower.lan.live import LanServer

    order: list[str] = []

    async def shutdown(_self: Any, sockets: Any = None) -> None:
        order.append("connections")

    monkeypatch.setattr(uvicorn.Server, "shutdown", shutdown)
    server = LanServer(uvicorn.Config("made_up:app"))
    server.before_stop = lambda: order.append("update")
    await server.shutdown()
    assert order == ["update", "connections"]


def test_the_way_back_by_hand_is_said_before_anything_changes(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    m, said = Machine(tmp_path), []
    real = m.run

    def run(argv: list[str], *rest: Any) -> tuple[int, str]:
        done = real(argv, *rest)
        if m.ran[-1] == "install":
            said.extend(r.getMessage() for r in caplog.records)
        return done

    m.run = run  # type: ignore[method-assign]
    m.perform(m.runner())
    assert any(recovery(m.prefix, m.work) in line for line in said)


# --- S3: not listed is not a mismatch -------------------------------------------------------------------------------


def test_a_wheel_pypi_does_not_list_yet_is_no_mismatch(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    m = Machine(tmp_path)
    outcome, _ = m.perform(Runner(run=m.run, digests=lambda _v: {}))
    assert outcome.error and "does not list" in outcome.error and WHEEL in outcome.error and "install" not in m.ran
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
    m2 = Machine(tmp_path / "2")
    outcome, _ = m2.perform(m2.runner(digest="0" * 64))
    assert outcome.error and "does not match" in outcome.error
    assert [r for r in caplog.records if r.levelname == "ERROR"]
