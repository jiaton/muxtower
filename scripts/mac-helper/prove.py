"""prove.py HELPER.ZIP TMUX OTHER_PYTHON: unpacks the built app and tries it with a tmux server of its own, in a new
folder. Prints a line for each thing tried, and exits 1 if one is not so. Ends what it started.

It shows what the program does. What macOS asks the owner, and for how long an answer holds, it cannot show."""

import ctypes
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "daemon/src"
sys.path.insert(0, str(SOURCE))

from muxtower.mac_helper.bundle import APP, MEMBERS, Manifest, Pin, Unsafe  # noqa: E402

# A program that starts the helper, ends its own children and goes on as the same process, as muxtower does to restart.
RESTARTS = """#!{python}
import json, os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, {source!r})
from muxtower.infra.restart import RESTARTED_ENV, exec_self, sweep_children
here = Path({here!r})
def say(name, **facts):
    (here / "part").write_text(json.dumps(facts)); (here / "part").rename(here / name)
if RESTARTED_ENV in os.environ:
    say("again", pid=os.getpid())
    sys.exit(0)
reader, writer = os.pipe()
os.set_inheritable(writer, True)
done = subprocess.run({command!r}, stdout=subprocess.PIPE, close_fds=False, check=True)
os.close(writer)
os.set_blocking(reader, False)
try:
    kept = os.read(reader, 1) != b""
except BlockingIOError:
    kept = True  # somebody still has the other end
own = subprocess.Popen(["sleep", "600"])
say("first", pid=os.getpid(), helper=int(done.stdout), kept=kept, own=own.pid)
while not (here / "go").exists():
    time.sleep(0.05)
sweep_children()
exec_self()
"""


def responsible(pid: int) -> int:
    """macOS's own answer: the process it counts this one's doings as."""
    return int(ctypes.CDLL(None).responsibility_get_pid_responsible_for_pid(ctypes.c_int(pid)))


def until(what: Callable[[], Any], seconds: float = 10.0) -> Any:
    end = time.monotonic() + seconds
    while not (found := what()) and time.monotonic() < end:
        time.sleep(0.05)
    return found


def processes() -> dict[int, tuple[int, str]]:
    """Each process that is not over yet: its parent and its command."""
    listed = subprocess.run(
        ["ps", "-A", "-ww", "-o", "pid=", "-o", "ppid=", "-o", "stat=", "-o", "command="],
        capture_output=True,
        text=True,
        check=True,
    )
    rows = (line.split(None, 3) for line in listed.stdout.splitlines())
    return {int(r[0]): (int(r[1]), r[3]) for r in rows if len(r) == 4 and not r[2].startswith("Z")}


class Proof:
    def __init__(
        self, folder: Path, archive: Path, tmux: str, other_python: str,
        starter: Path = HERE / "start.py", responsible: Callable[[int], int] = responsible,
    ) -> None:  # fmt: skip
        self.folder, self.tmux, self.other_python = folder, tmux, other_python
        self.starter, self.responsible = starter, responsible
        self.bad: list[str] = []
        self.sockets: list[str] = []
        self.env = {"PATH": "/usr/bin:/bin", "HOME": str(folder), "TMUX_TMPDIR": str(folder), "SHELL": "/bin/sh",
                    "TERM": "xterm-256color", "LANG": "C", "PYTHONDONTWRITEBYTECODE": "1"}  # fmt: skip
        self.data = archive.read_bytes()
        with zipfile.ZipFile(archive) as z:
            first, second, third = (Pin.of(z.read(name)) for name, _ in MEMBERS)
        self.manifest = Manifest(Pin.of(self.data), (first, second, third))
        for (name, mode), data in zip(MEMBERS, self.manifest.verify(self.data), strict=True):
            file = folder / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(data)
            file.chmod(mode)
        self.helper = str(folder / MEMBERS[1][0])
        self.signed = shutil.which("codesign") is not None

    def ok(self, what: str, yes: object, fact: object = "") -> None:
        if not yes:
            self.bad.append(what)
        print(f"{'ok    ' if yes else 'NOT OK'} {what}" + (f"  [{fact}]" if fact != "" else ""), flush=True)

    def run(self, *args: str, seconds: float = 20) -> "subprocess.CompletedProcess[str]":
        return subprocess.run(
            args, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=seconds
        )

    def ask(self, socket: str, *args: str) -> str:
        """Of the server on that socket, never starting one."""
        return self.run(self.tmux, "-N", "-L", socket, *args).stdout.strip()

    def server(self, socket: str) -> int:
        return int(self.ask(socket, "display-message", "-p", "#{pid}") or 0)

    def command(self, socket: str, tmux: str = "", python: str = "") -> list[str]:
        if socket not in self.sockets:
            self.sockets.append(socket)
        return [python or sys.executable, "-I", "-S", str(self.starter), self.helper, tmux or self.tmux, socket]

    def start(self, socket: str, tmux: str = "", python: str = "") -> int:
        """The helper's pid, 0 when it was not started."""
        return int(self.run(*self.command(socket, tmux, python)).stdout or 0)

    def session(self, socket: str) -> list[int]:
        """A session whose shell started a program: both."""
        self.ask(socket, "new-session", "-d", "-s", "one", "sleep 600 & wait")
        self.ask(socket, "set-option", "-s", "exit-empty", "on")  # `-D` turned it off
        shell = int(self.ask(socket, "display-message", "-p", "-t", "one", "#{pane_pid}") or 0)
        started = until(lambda: [p for p, (parent, _) in processes().items() if parent == shell])
        return [shell, *(started or [0])]

    def over(self, *pids: int) -> bool:
        """Each was started, and has ended."""
        return all(pids) and bool(until(lambda: not set(pids) & set(processes())))

    def counts_as_the_helpers(self) -> None:
        if self.signed:
            seal = self.run("codesign", "--verify", "--strict", "--all-architectures", str(self.folder / APP))
            self.ok("unpacked by Python, its signature holds", seal.returncode == 0, seal.stderr.strip())
        other = self.folder / "other/tmux"
        other.parent.mkdir()
        shutil.copy(self.tmux, other)
        if self.signed:  # another program for macOS, too
            self.run("codesign", "--force", "--sign", "-", "--identifier", "other.tmux", str(other))
        for n, (what, tmux, python) in enumerate(
            [
                ("tmux", "", ""),
                ("another copy of tmux", str(other), ""),
                ("started by another Python", "", self.other_python),
            ]
        ):
            socket = f"counts-{n}"
            helper = self.start(socket, tmux, python)
            server = until(lambda s=socket: self.server(s)) or 0
            running = processes()
            self.ok(f"{what}: the server is the helper's child", helper and running.get(server, (0, ""))[0] == helper)
            self.ok(f"{what}: the helper is not ours", helper and running[helper][0] != os.getpid())
            pids = self.session(socket)
            self.ok(
                f"{what}: what runs in it counts as the helper's",
                all(pids) and {self.responsible(p) for p in pids} == {helper},
            )
            self.ok(f"{what}: so does the helper itself", self.responsible(helper) == helper)
            self.ask(socket, "kill-session", "-t", "one")
            self.ok(f"{what}: with its last session all of it ends", self.over(helper, server, *pids))
        self.sockets.append("ordinary")
        self.run(self.tmux, "-L", "ordinary", "new-session", "-d", "-s", "one", "sleep 600 & wait")
        pids = self.session("ordinary")
        names = {processes().get(self.responsible(p), (0, "nobody"))[1] for p in pids}
        self.ok(
            "an ordinary server: what runs in it does not", all(pids) and not any(self.helper in name for name in names)
        )

    def outlives_a_restart(self) -> None:
        here = self.folder / "restarts"
        here.mkdir()
        script = here / "program"
        command = self.command("restarts")
        script.write_text(RESTARTS.format(python=sys.executable, source=str(SOURCE), here=str(here), command=command))
        script.chmod(0o755)
        log = (here / "log").open("w")
        program = subprocess.Popen([str(script)], env=self.env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            if not until((here / "first").exists, 20):
                self.ok("restart: started", False, (here / "log").read_text()[-400:])
                return
            first = json.loads((here / "first").read_text())
            helper = first["helper"]
            self.ok("restart: no file of the program's is open in the helper", not first["kept"])
            self.ok(
                "restart: the helper is not its child", processes().get(helper, (program.pid, ""))[0] != program.pid
            )
            server = until(lambda: self.server("restarts")) or 0
            pids = self.session("restarts")
            (here / "go").touch()
            self.ok("restart: it went on as the same process", program.wait(60) == 0 and
                    json.loads((here / "again").read_text())["pid"] == first["pid"])  # fmt: skip
            running = processes()
            self.ok("restart: its own child was ended", first["own"] not in running)
            self.ok("restart: helper, server and session live on", {helper, server, *pids} <= set(running))
            self.ok("restart: still the helper's", {self.responsible(p) for p in pids} == {helper})
        finally:
            if program.poll() is None:
                program.kill()
                program.wait()

    def starts_one_or_none(self) -> None:
        missing = self.start("missing", str(self.folder / "no/tmux"))
        self.ok("tmux is missing: the helper ends, no server", self.over(missing) and not self.server("missing"))
        old = self.folder / "old-tmux"
        old.write_text('#!/bin/sh\necho "usage: tmux" >&2\nexit 1\n')
        old.chmod(0o755)
        self.ok(
            "a tmux that does not know -D: its code, no server",
            self.run(self.helper, str(old), "old").returncode == 1 and not self.server("old"),
        )
        helper = self.start("twice")
        server = until(lambda: self.server("twice")) or 0
        again = self.start("twice")
        self.ok(
            "a second start: it ends, the first server stays",
            server and self.over(again) and self.server("twice") == server,
        )
        if helper:  # 0 would be all of our own
            os.kill(helper, signal.SIGTERM)
        self.ok("the helper is asked to end: the server ends with it", self.over(helper, server))
        without = "import runpy, sys; sys.exit(runpy.run_path(sys.argv[1])['main'](sys.argv[2:], object()))"
        command = self.command("without")
        result = self.run(command[0], "-I", "-S", "-c", without, str(HERE / "start.py"), *command[4:])
        self.ok(
            "a system without the call: nothing is started",
            result.returncode == 3 and not result.stdout and not self.server("without"),
        )
        changed = bytearray(self.data)
        changed[len(changed) // 2] ^= 1
        try:
            self.manifest.verify(bytes(changed))
            self.ok("one bit of the zip changed: refused", False)
        except Unsafe:
            self.ok("one bit of the zip changed: refused", True)

    def away(self) -> None:
        """Every server of ours asked to end, and the app removed."""
        for socket in self.sockets:
            self.ask(socket, "kill-server")
        shutil.rmtree(self.folder / APP)
        left = until(lambda: not self.left()) is True
        self.ok("taken away: no process of it is left", left, "" if left else self.left())
        gone = self.start("gone")
        self.ok("the app is missing: nothing is started", not gone and not self.server("gone"))

    def left(self) -> list[str]:
        return [f"{pid} {command}" for pid, (_, command) in processes().items() if str(self.folder) in command]

    def all(self) -> int:
        try:
            for part in (self.counts_as_the_helpers, self.outlives_a_restart, self.starts_one_or_none):
                try:
                    part()
                except Exception as exc:  # the next part is still tried
                    self.ok(f"{part.__name__}: {type(exc).__name__}: {exc}", False)
        finally:
            self.away()
        print(f"{len(self.bad)} not ok", *self.bad, sep="\n  ")
        return 1 if self.bad else 0


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("needs the Python muxtower needs: 3.11 or later")
    # /tmp: the path of a socket has room for 104 bytes
    print(sys.version, subprocess.run([sys.argv[2], "-V"], capture_output=True, text=True).stdout, flush=True)
    sys.exit(
        Proof(Path(tempfile.mkdtemp(prefix="mxh.", dir="/tmp")).resolve(), Path(sys.argv[1]), *sys.argv[2:4]).all()
    )
