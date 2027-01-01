"""The command's socket itself: where it is, whose it is, and who may listen on it. Then a real `muxtower serve`, from
its start to one after it was killed. Folders of the test's own, free ports."""

import asyncio
import contextlib
import errno
import fcntl
import os
import pwd
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import uvicorn

from muxtower.cli.client import DaemonError, LocalDaemon
from muxtower.command import listener, places
from muxtower.command.link import OLD_TOKEN, NoSocket, by_port, by_socket, version
from muxtower.command.listener import CommandSocket
from muxtower.config import load_settings

ME = os.geteuid()


@pytest.fixture
def opened(short: Path) -> Iterator[Callable[[Path], CommandSocket]]:
    made: list[CommandSocket] = []

    def open_one(state: Path) -> CommandSocket:
        made.append(CommandSocket(state))
        made[-1].open()
        return made[-1]

    yield open_one
    for one in made:
        one.close()


def at(command: CommandSocket) -> Path:
    assert command.place is not None
    return command.place.socket


def mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def test_only_its_user_gets_to_it(short: Path, opened: Callable[[Path], CommandSocket]) -> None:
    (short / "s" / "run").mkdir(parents=True)
    (short / "s" / "run").chmod(0o755)  # made by something else: closed, as it is ours
    command = opened(short / "s")
    assert at(command) == short / "s" / "run" / "command.sock"
    assert (mode(at(command).parent), mode(at(command))) == (0o700, 0o600)
    by_socket(short / "s", 1).close()
    command.close()
    assert not (short / "s" / "run" / "command.sock").exists()


def test_a_place_that_is_not_ours_or_open_to_others_is_not_used(short: Path) -> None:
    folder, link, wide = short / "own", short / "link", short / "wide"
    folder.mkdir(mode=0o700)
    link.symlink_to(folder)
    wide.mkdir()
    wide.chmod(0o750)
    (folder / "file").write_text("")
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(folder / "sock"))
    (folder / "sock").chmod(0o660)
    places.private_folder(folder, [ME])
    for path, allowed, why in (
        (link, [ME], "no folder"), (wide, [ME], "open to other users"), (folder, [ME + 1], "another user"),
        (short / "none", [ME], "No such file"),
    ):  # fmt: skip
        with pytest.raises(places.Unusable, match=why):
            places.private_folder(path, allowed)
    for name, why in (("file", "no socket"), ("sock", "open to other users")):
        with pytest.raises(places.Unusable, match=why):
            places.private_socket(folder / name, [ME])


def test_another_users_daemon_is_not_talked_to(
    short: Path, opened: Callable[[Path], CommandSocket], monkeypatch: pytest.MonkeyPatch
) -> None:
    opened(short / "s")
    monkeypatch.setattr("muxtower.command.link.owners", lambda state_dir: [ME + 1])
    with pytest.raises(NoSocket, match="belongs to another user"):
        by_socket(short / "s", 1)


def test_root_talks_to_the_daemon_of_the_state_folders_owner(short: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert places.owners(short) == [ME]
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    assert places.owners(short) == list(dict.fromkeys([ME, 0]))
    assert places.owners(short / "none") == [0]
    found = [str(p.socket.parent.name) for p in places.places(short, places.owners(short))]
    assert found == ["run", *(f"muxtower-{uid}" for uid in dict.fromkeys([ME, 0]))]


def test_a_long_state_folder_has_its_socket_in_tmp(short: Path, opened: Callable[[Path], CommandSocket]) -> None:
    state = short / ("long" * 25)
    command = opened(state)
    assert at(command).parent == short / "tmp" / f"muxtower-{ME}" and mode(at(command).parent) == 0o700
    (short / "other").symlink_to(state)  # one folder, written another way
    by_socket(short / "other", 1).close()
    assert at(opened(short / "s")).parent == short / "s" / "run"
    fits = short / ("x" * (places.LONGEST - len(str(short)) - len("//run/command.sock")))
    assert len(str(at(opened(fits)))) == places.LONGEST


def test_a_first_place_that_cannot_hold_it_leaves_the_second(
    short: Path, opened: Callable[[Path], CommandSocket], caplog: pytest.LogCaptureFixture
) -> None:
    (short / "s" / "run").mkdir(parents=True, mode=0o700)
    (short / "s" / "run" / "command.sock").write_text("somebody's")
    command = opened(short / "s")
    assert at(command).parent.parent == short / "tmp" and "is in the way" in caplog.text
    by_socket(short / "s", 1).close()
    command.close()
    assert (short / "s" / "run" / "command.sock").read_text() == "somebody's"


def test_a_socket_nobody_listens_on_is_replaced_and_anothers_is_left(
    short: Path, opened: Callable[[Path], CommandSocket], caplog: pytest.LogCaptureFixture
) -> None:
    path = short / "s" / "run" / "command.sock"
    path.parent.mkdir(parents=True, mode=0o700)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(path))
        sock.listen(1)
        assert opened(short / "s").place is None and "another daemon answers" in caplog.text
    assert path.exists()  # as a killed daemon leaves it
    first = opened(short / "s")
    assert at(first) == path
    ours = path.lstat().st_ino
    second = opened(short / "s")
    assert second.place is None and "another daemon holds" in caplog.text
    assert not list((short / "tmp").iterdir())  # nor in the second place
    second.close()
    assert path.lstat().st_ino == ours
    by_socket(short / "s", 1).close()


def test_what_took_its_place_is_not_removed(short: Path, opened: Callable[[Path], CommandSocket]) -> None:
    command = opened(short / "s")
    path = at(command)
    path.rename(path.with_name("kept"))  # its inode stays in use: no new file can get it
    path.write_text("another's")
    command.close()
    command.close()
    assert path.read_text() == "another's"


def test_a_uvicorn_that_is_not_as_expected_leaves_no_socket(
    short: Path,
    opened: Callable[[Path], CommandSocket],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    command = opened(short / "s")
    path = at(command)

    class Other:
        def __init__(self, app: Any, **_: Any) -> None: ...

        def load(self) -> None: ...

    monkeypatch.setattr(listener.uvicorn, "Config", Other)
    running = SimpleNamespace(loaded_app=None, access_log=False)
    asyncio.run(command.accept(running, None, None))
    assert not path.exists() and f"this uvicorn ({uvicorn.__version__}) is not as expected" in caplog.text


# --- muxtower serve -------------------------------------------------------------------------------------------------


SLOW = 90.0  # for a daemon to start on a busy machine: a limit, never waited out


def until(seen: Callable[[], bool], else_say: Callable[[], str] = str) -> None:
    end = time.monotonic() + SLOW
    while not seen():
        assert time.monotonic() < end, else_say()
        time.sleep(0.05)


class Serving:
    """`muxtower serve` with a HOME, a state folder and a port of its own."""

    def __init__(self, folder: Path, state: Path) -> None:
        self.folder, self.state = folder, state
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        (folder / "home").mkdir()
        (folder / "config.toml").write_text("adopt_sockets = []\nserve_ui = false\n")
        self.log = folder / "log"
        self.running: list[subprocess.Popen[bytes]] = []
        overrides = {"state_dir": state, "port": self.port}
        self.command = LocalDaemon(load_settings(config_file=folder / "config.toml", env={}, overrides=overrides))

        # No session is started here: a tmux that has no server, whether this machine has one or none.
        (folder / "bin").mkdir()
        (folder / "bin" / "tmux").write_text("#!/bin/sh\necho 'no server running' >&2\nexit 1\n")
        (folder / "bin" / "tmux").chmod(0o755)
        home = folder / "home"
        self.env = {
            "HOME": str(home), "PATH": f"{folder / 'bin'}:{os.environ['PATH']}", "MUXTOWER_STATE_DIR": str(state),
            "MUXTOWER_PORT": str(self.port), "TMUX_TMPDIR": str(home), "XDG_CONFIG_HOME": str(home / "c"),
            "LANG": "C.UTF-8", "MUXTOWER_NO_SETUP": "1",
        }  # fmt: skip

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        argv = [sys.executable, "-m", "muxtower", *args]
        return subprocess.run(  # noqa: S603
            argv, env=self.env, cwd=self.folder, capture_output=True, text=True, timeout=SLOW
        )

    def refusal(self) -> str:
        """What a command says that gets no answer; empty: it got one."""
        try:
            self.command.request("GET", "/v1/devices")
        except DaemonError as exc:
            return str(exc)
        return ""

    def start(self) -> subprocess.Popen[bytes]:
        argv = [sys.executable, "-m", "muxtower", "serve", "--config", str(self.folder / "config.toml")]
        with self.log.open("ab") as log:
            self.running.append(
                subprocess.Popen(  # noqa: S603
                    [*argv, "--port", str(self.port)], env=self.env, cwd=self.folder, stdout=log, stderr=log
                )
            )
        return self.running[-1]

    def seen(self) -> str:
        """Which of its daemons run, who listens on its port, and what they wrote."""
        ends = ", ".join(f"{d.pid}: {'runs' if d.poll() is None else d.poll()}" for d in self.running)
        argv = ["lsof", "-nP", f"-iTCP:{self.port}", "-sTCP:LISTEN"]
        if shutil.which("ss"):
            argv = ["ss", "-ltnp", f"sport = :{self.port}"]
        try:
            listens = subprocess.run(argv, capture_output=True, text=True, timeout=10).stdout  # noqa: S603, S607
        except (OSError, subprocess.SubprocessError):
            listens = "not known"
        return f"daemons {ends}\nlistening on {self.port}:\n{listens}\n{self.log.read_text()[-4000:]}"

    def answers(self, daemon: subprocess.Popen[bytes]) -> None:
        until = time.monotonic() + SLOW
        while True:
            assert daemon.poll() is None, self.log.read_text()[-2000:]
            with contextlib.suppress(DaemonError):
                assert self.command.request("GET", "/v1/devices") == []
                return
            assert time.monotonic() < until, self.log.read_text()[-2000:]
            time.sleep(0.1)


@pytest.fixture
def serving(short: Path) -> Iterator[Callable[[Path], Serving]]:
    made: list[Serving] = []

    def one(state: Path) -> Serving:
        made.append(Serving(short, state))
        return made[-1]

    yield one
    for each in made:
        for daemon in each.running:
            if daemon.poll() is None:
                daemon.kill()
                daemon.wait(10)


def test_a_command_works_from_a_start_to_one_after_it_was_killed(
    short: Path, serving: Callable[[Path], Serving]
) -> None:
    state = short / "s"
    state.mkdir()
    (state / OLD_TOKEN).write_text("made-up")
    one = serving(state)
    path = state / "run" / "command.sock"
    daemon = one.start()
    one.answers(daemon)
    assert not (state / OLD_TOKEN).exists() and mode(path) == 0o600
    daemon.kill()  # -9
    daemon.wait(10)
    assert path.is_socket() and not one.command.running()
    with pytest.raises(DaemonError, match="cannot reach the daemon"):
        one.command.request("GET", "/v1/devices")
    daemon = one.start()
    one.answers(daemon)
    assert one.command.running()
    asked = one.run("trigger", "--list")  # the command itself, as from a terminal
    assert asked.returncode == 0, asked.stderr
    daemon.send_signal(signal.SIGTERM)
    assert daemon.wait(SLOW) in (0, -signal.SIGTERM) and not path.exists()
    assert "Traceback" not in one.log.read_text()


def test_a_command_works_where_the_state_folder_has_a_long_path(
    short: Path, serving: Callable[[Path], Serving], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(places, "TMP", Path("/tmp"))  # noqa: S108 - as the daemon it starts has it
    state = short / ("long" * 25)
    one = serving(state)
    [place] = places.places(state, [ME])
    try:
        one.answers(one.start())
        assert place.socket.is_socket() and not (state / "run").exists()
    finally:
        for daemon in one.running:
            daemon.terminate()
            daemon.wait(SLOW)
        place.lock.unlink(missing_ok=True)
    assert not place.socket.exists()


def test_a_start_that_fails_on_the_port_leaves_the_older_daemons_commands(
    short: Path, serving: Callable[[Path], Serving]
) -> None:
    state = short / "s"
    state.mkdir()
    (state / OLD_TOKEN).write_text("made-up")
    one = serving(state)
    with socket.create_server(("127.0.0.1", one.port)):
        assert one.start().wait(SLOW) != 0
    assert (state / OLD_TOKEN).read_text() == "made-up" and not (state / "run" / "command.sock").exists()


def test_a_daemon_that_finds_the_place_held_gets_it_once_it_is_free(
    short: Path, serving: Callable[[Path], Serving]
) -> None:
    """As when it starts while one before it still ends."""
    state = short / "s"
    (state / "run").mkdir(parents=True, mode=0o700)
    one = serving(state)
    held = os.open(state / "run" / "command.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(held, fcntl.LOCK_EX)
    daemon = one.start()
    until(lambda: "try again in a few seconds" in one.refusal())  # its port answers, its socket does not
    time.sleep(2.5)  # it looked again meanwhile
    assert one.refusal()
    os.close(held)
    one.answers(daemon)
    log = one.log.read_text()
    assert log.count("another daemon holds") == 1 and log.count("the muxtower command reaches this daemon") == 1


def test_of_two_started_at_once_the_one_that_serves_gets_it(short: Path, serving: Callable[[Path], Serving]) -> None:
    one = serving(short / "s")
    before = one.start()  # makes the database, which the two then need not both make
    one.answers(before)
    before.terminate()
    before.wait(SLOW)
    for _ in range(2):
        one.start()
    until(lambda: any(d.poll() is not None for d in one.running[1:]), one.seen)
    [serves] = [d for d in one.running if d.poll() is None]
    one.answers(serves)
    assert one.start().wait(SLOW) != 0  # nor does one that fails on the port later take it away
    one.answers(serves)


def test_one_started_while_another_ends_its_connections_answers(
    short: Path, serving: Callable[[Path], Serving]
) -> None:
    one = serving(short / "s")
    first = one.start()
    one.answers(first)
    with socket.create_connection(("127.0.0.1", one.port)) as unfinished:
        unfinished.sendall(b"POST /v1/pair/claim HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 9\r\n\r\n{")
        time.sleep(0.3)
        first.terminate()
        until(lambda: version(by_port(one.command.url, 1)) is None)
        first.send_signal(signal.SIGSTOP)  # it still waits for that request, for as long as the second needs
        assert first.poll() is None
        second = one.start()
        one.answers(second)
        assert first.poll() is None
        first.send_signal(signal.SIGCONT)
    first.wait(SLOW)
    one.answers(second)  # what the first removes as it ends is its own


def test_a_socket_whose_file_is_gone_is_opened_again(short: Path, serving: Callable[[Path], Serving]) -> None:
    one = serving(short / "s")
    daemon = one.start()
    one.answers(daemon)
    (short / "s" / "run" / "command.sock").unlink()
    one.answers(daemon)
    (short / "s" / "run").rename(short / "gone")  # its lock too, at once
    one.answers(daemon)


def test_after_its_end_it_opens_nothing(
    short: Path, opened: Callable[[Path], CommandSocket], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(listener, "RETRY_SECONDS", 0.01)
    first, second = opened(short / "s"), opened(short / "s")
    running = SimpleNamespace(loaded_app=None, access_log=False)

    async def ends() -> None:
        await second.accept(running, uvicorn.server.ServerState(), {})
        await asyncio.sleep(0.05)
        second.close()
        first.close()
        await asyncio.sleep(0.05)

    asyncio.run(ends())
    second.open()
    assert second.place is None and not list((short / "s" / "run").glob("*.sock"))


def _held(folder: Path) -> list[str]:
    """What this process has open there, sockets by their number."""
    fds = [os.path.join("/proc/self/fd", fd) for fd in os.listdir("/proc/self/fd")]
    found = [os.readlink(fd) for fd in fds if os.path.lexists(fd)]
    return sorted(name for name in found if name.startswith((str(folder), "socket:")))


@pytest.mark.skipif(sys.platform != "linux", reason="/proc")
def test_a_try_that_fails_or_is_ended_keeps_nothing_open(
    short: Path,
    opened: Callable[[Path], CommandSocket],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    before = _held(short)
    first = opened(short / "s")
    with_first = _held(short)
    waiting = opened(short / "s")
    for _ in range(3):
        waiting.open()
    assert _held(short) == with_first and caplog.text.count("another daemon holds") == 1
    first.close()
    clear = listener._clear

    def ended_now(path: Path, uid: int) -> None:
        clear(path, uid)
        waiting.close()

    monkeypatch.setattr(listener, "_clear", ended_now)
    waiting.open()
    assert waiting.place is None and _held(short) == before
    assert not (short / "s" / "run" / "command.sock").exists()


def test_a_second_close_leaves_what_the_next_daemon_opened(
    short: Path, opened: Callable[[Path], CommandSocket]
) -> None:
    first = opened(short / "s")
    first.close()
    second = opened(short / "s")
    first.close()
    assert at(second).is_socket()
    by_socket(short / "s", 1).close()


def test_a_surprise_does_not_end_the_looking(
    short: Path,
    opened: Callable[[Path], CommandSocket],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(listener, "RETRY_SECONDS", 0.01)
    command = opened(short / "s")
    running = SimpleNamespace(loaded_app=None, access_log=False)
    folder = listener._folder

    def surprise(path: Path, uid: int) -> None:
        raise RuntimeError("made up")

    async def looks() -> None:
        await command.accept(running, uvicorn.server.ServerState(), {})
        monkeypatch.setattr(listener, "_folder", surprise)
        at(command).unlink()
        async with asyncio.timeout(SLOW):
            while "made up" not in caplog.text:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
            assert command.place is None
            monkeypatch.setattr(listener, "_folder", folder)
            while command.place is None:
                await asyncio.sleep(0.01)
        assert at(command).is_socket()
        command.close()

    asyncio.run(looks())
    assert caplog.text.count("made up") == 1


def test_a_daemon_that_starts_has_a_time_not_a_number_of_tries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    daemon = LocalDaemon(load_settings(config_file=tmp_path / "none", env={}, overrides={"state_dir": tmp_path}))
    monkeypatch.setattr("muxtower.cli.client.START_SECONDS", 0.5)
    tries: list[float] = []

    def slow() -> bool:
        tries.append(time.monotonic())
        time.sleep(0.2)
        return False

    monkeypatch.setattr(daemon, "running", slow)
    assert not daemon._comes_up() and len(tries) <= 2


# Run as root by the tests' own Python, which that user may not be able to read: it becomes them, then connects.
AS_ANOTHER = """import os, socket, sys
gid, uid = int(sys.argv[2]), int(sys.argv[3])
os.setgroups([]); os.setgid(gid); os.setuid(uid)
assert (os.getuid(), os.geteuid(), os.getgid(), os.getegid()) == (uid, uid, gid, gid)
print(socket.socket(socket.AF_UNIX).connect_ex(sys.argv[1]))"""


@pytest.mark.skipif(not os.environ.get("MUXTOWER_TEST_OTHER_USER"), reason="needs another user, and sudo to be it")
def test_another_user_is_refused_by_the_system(short: Path, opened: Callable[[Path], CommandSocket]) -> None:
    short.chmod(0o755)  # what refuses is its own folder, then the socket
    path = at(opened(short / "s"))
    (short / "s").chmod(0o755)
    other = pwd.getpwnam(os.environ["MUXTOWER_TEST_OTHER_USER"])
    assert other.pw_uid not in (0, ME)
    argv = ["sudo", "-n", sys.executable, "-I", "-B", "-c", AS_ANOTHER, str(path), str(other.pw_gid), str(other.pw_uid)]

    def answer() -> str:
        done = subprocess.run(argv, cwd="/", capture_output=True, text=True, timeout=SLOW)  # noqa: S603
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    assert answer() == str(errno.EACCES)
    path.parent.chmod(0o755)
    assert answer() == str(errno.EACCES)
    path.chmod(0o666)
    assert answer() == "0"  # it can get there: the modes were what refused it
