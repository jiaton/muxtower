"""An update that was cut off half way: the old version back in place before anything of the new one runs.

An update changes the environment this daemon runs from (`runner.py`). Killed in the middle, or with the machine, it
leaves new files that nobody checked; started on them, the daemon would run their migrations and then go back to an
old version that does not know that database. So `muxtower serve` looks here first (`muxtower/__main__.py`), before
its settings, its database and every heavy import. Only the standard library: the files around may be half of each.

- The run's folder (`<state>/update/<run>`) has a marker, `marker.json`: how far it is, the environment, the
  versions, the daemon that does it, and the process group of the step that runs.
- While the environment differs from the copy in that folder and is not checked, it has a pointer to the folder in
  itself (`.muxtower-update`): found with no settings read, and gone with the files it came with.
- `snapshot` there is whole: it is copied under another name and then renamed. It is never given up before the
  environment is whole again, so putting it back can be cut off anywhere and done again.

An installer can outlive its daemon (a session of its own; systemd's `KillMode=process`), so it is waited for, then
stopped when it is surely ours. Else nothing is put back under it, and the daemon says so and does not start."""

import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

MARKER = "marker.json"
POINTER = ".muxtower-update"
RUN_ENV = "MUXTOWER_UPDATE_RUN"  # in the environment of each step, and of all it starts: whose it is
RESTARTED_ENV = "MUXTOWER_RESTARTED"  # set for the new process: it waits for its port to be free
WAIT_SECONDS = 60.0
GRACE_SECONDS = 5.0
# Before it gives up: a service manager starts it again, and systemd stops doing so after a few quick failures (our own
# unit: 5 starts in 120 s, 5 s apart).
PAUSE_SECONDS = 30.0
STAGED, ASIDE = ".update-restore", ".update-failed"  # beside the environment, on another file system than the copy

# How far a run is. The environment is untouched before INSTALLING, whole and checked from INSTALLED on.
FETCHING, INSTALLING, INSTALLED, ROLLED_BACK = "fetching", "installing", "installed", "rolled_back"


# --- the marker and the pointer -------------------------------------------------------------------------------------


def _save(path: Path, text: str) -> None:
    new = path.with_name(path.name + ".new")
    with new.open("w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(new, path)


def read(work: Path) -> dict[str, Any] | None:
    try:
        found = json.loads((work / MARKER).read_text())
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def pointed(prefix: Path) -> Path | None:
    """The run's folder with the only whole copy of an environment that is half changed; None: it is whole."""
    try:
        return Path((prefix / POINTER).read_text().strip())
    except OSError:
        return None


def write(work: Path, marker: dict[str, Any]) -> None:
    _save(work / MARKER, json.dumps(marker))


def _set(work: Path, **changed: Any) -> None:
    marker = read(work)
    if marker is not None:
        write(work, {**marker, **changed})


def begin(work: Path, prefix: Path, from_version: str, version: str) -> None:
    write(work, {
        "id": work.name, "state": FETCHING, "prefix": str(prefix), "from": from_version, "version": version,
        "boot": boot(), "daemon": identity(os.getpid()), "step": None,
    })  # fmt: skip


def changing(work: Path) -> None:
    """The copy is whole, and the environment is about to change."""
    _set(work, state=INSTALLING)
    marker = read(work)
    if marker is None:
        raise OSError("the update's marker cannot be read")
    _save(Path(marker["prefix"]) / POINTER, os.path.abspath(work))


def unchanged(prefix: Path, work: Path) -> None:
    """Disarm recovery when the first atomic change failed before it replaced anything."""
    if pointed(prefix) == work.absolute():
        (prefix / POINTER).unlink()
    _set(work, state=FETCHING)


def installed(work: Path) -> None:
    """The new version is in and checked: it stays, whatever happens now."""
    marker = read(work)
    _set(work, state=INSTALLED, step=None)
    if marker is not None:
        (Path(marker["prefix"]) / POINTER).unlink(missing_ok=True)


def rolled_back(work: Path) -> None:
    _set(work, state=ROLLED_BACK, step=None)


def stepping(work: Path, pid: int | None) -> None:
    """A step runs, leader of a process group of its own; None: it ended."""
    _set(work, step=identity(pid) if pid is not None else None)


# --- whose process it is --------------------------------------------------------------------------------------------


def _asked(*argv: str) -> str | None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=5, check=False)  # noqa: S603 - fixed words
    except (OSError, subprocess.SubprocessError):
        return None
    return " ".join(done.stdout.split()) or None


def boot() -> str | None:
    """This start of the machine: process numbers from before it say nothing."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return _asked("sysctl", "-n", "kern.bootsessionuuid")


def _stat(pid: int | str) -> list[str]:
    """Linux: a process's `stat` after its name (which may hold anything): state, parent, group, …"""
    return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()


def started(pid: int) -> str | None:
    """When a process started; with its number, that process and no other. None: there is none."""
    if os.path.isdir("/proc/self"):
        try:
            return _stat(pid)[19]
        except (OSError, IndexError):
            return None
    return _asked("ps", "-o", "lstart=", "-p", str(pid))


def identity(pid: int) -> dict[str, Any]:
    return {"pid": pid, "start": started(pid)}


def _same(process: Any) -> bool:
    return (
        isinstance(process, dict) and process.get("start") is not None and started(process["pid"]) == process["start"]
    )


def group_alive(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def surely_ours(step: dict[str, Any], run: str) -> bool:
    """Its leader is the one we started; or, the leader gone, a process of the group carries our run's name (Linux)."""
    if _same(step):
        return True
    said = f"{RUN_ENV}={run}".encode()
    try:
        numbers = [n for n in os.listdir("/proc") if n.isdigit()]
    except OSError:
        return False
    for number in numbers:
        try:
            if int(_stat(number)[2]) == step["pid"] and said in Path(f"/proc/{number}/environ").read_bytes().split(
                b"\0"
            ):
                return True
        except (OSError, IndexError, ValueError):
            continue
    return False


def _gone(step: dict[str, Any]) -> bool:
    """Nothing of it is left. Its number led by another process now: the group is another's too."""
    if not group_alive(step["pid"]):
        return True
    leader = started(step["pid"])
    return leader is not None and step.get("start") is not None and leader != step["start"]


def _within(seconds: float, true: Callable[[], bool]) -> bool:
    end = time.monotonic() + seconds
    while not true():
        if time.monotonic() >= end:
            return False
        time.sleep(0.1)
    return True


def stop_step(work: Path) -> None:
    """The step this very process runs, ended with all it started."""
    step = (read(work) or {}).get("step")
    if step and not _gone(step) and _same(step):
        try:
            os.killpg(step["pid"], signal.SIGKILL)
        except ProcessLookupError:
            pass


def _ended(marker: dict[str, Any], wait: float, grace: float) -> bool:
    """Whether nothing of the cut off update writes any more: waited for, then stopped if it is surely ours."""
    step = marker.get("step")
    if not step or (marker.get("boot") and marker["boot"] != boot()):
        return True
    if _within(0, lambda: _gone(step)):
        return True
    _say(f"an install the last update started is still running: waiting up to {wait:g} s for it")
    if _within(wait, lambda: _gone(step)):
        return True
    for sent in (signal.SIGTERM, signal.SIGKILL):
        if not surely_ours(step, marker["id"]):
            return _gone(step)
        try:
            os.killpg(step["pid"], sent)
        except (ProcessLookupError, PermissionError):
            pass
        if _within(grace, lambda: _gone(step)):
            return True
    return False


# --- putting it back ------------------------------------------------------------------------------------------------


def same_device(work: Path, prefix: Path) -> bool:
    return os.stat(work).st_dev == os.stat(prefix.parent).st_dev


def recovery(prefix: Path, work: Path) -> str:
    """The command that puts the old version back by hand, whether an environment is there or not."""
    env, snapshot = shlex.quote(str(prefix)), shlex.quote(str(work / "snapshot"))
    bad = shlex.quote(f"{prefix}.bad")
    try:
        move = "mv" if same_device(work, prefix) else "cp -a"
    except OSError:
        move = "cp -a"  # works across file systems too
    return f"test ! -e {env} || mv {env} {bad} && {move} {snapshot} {env}"


def tidy(prefix: Path) -> None:
    """What a restore that was cut off left beside a whole environment."""
    for name in (STAGED, ASIDE):
        shutil.rmtree(prefix.with_name(prefix.name + name), ignore_errors=True)


def _swap(whole: Path, prefix: Path, aside: Path) -> None:
    there = prefix.exists()
    if there:
        os.rename(prefix, aside)
    try:
        os.rename(whole, prefix)
    except OSError:
        if there:
            os.rename(aside, prefix)  # never leave no environment at all
        raise


def _clear(folder: Path) -> None:
    if folder.exists():
        shutil.rmtree(folder)


def restore(prefix: Path, work: Path) -> None:
    """The copy back in place of what the install left, never half of it: renamed when on one file system; else copied
    next to the environment first, then swapped in by two renames. OSError: it is as it was, or the copy is whole
    still. What an earlier try left goes first; the copy is never among it."""
    snapshot = work / "snapshot"
    if not snapshot.is_dir():
        raise FileNotFoundError(f"no copy of the old version in {work}")
    staged, aside = prefix.with_name(prefix.name + STAGED), prefix.with_name(prefix.name + ASIDE)
    _clear(staged)
    if same_device(work, prefix):
        _clear(work / "failed")
        _swap(snapshot, prefix, work / "failed")
        return
    try:
        shutil.copytree(snapshot, staged, symlinks=True)
    except OSError:
        shutil.rmtree(staged, ignore_errors=True)  # a partial copy goes; the environment is untouched
        raise
    _clear(aside)
    _swap(staged, prefix, aside)
    shutil.rmtree(aside, ignore_errors=True)


# --- at the start of `muxtower serve` -------------------------------------------------------------------------------


def _say(text: str) -> None:
    print(f"muxtower: {text}", file=sys.stderr, flush=True)  # no logging is set up yet


def self_command(argv: list[str] | None = None, python: str | None = None) -> list[str]:
    """How this daemon starts itself again, as it was started: by its console script (`bin/muxtower`, which pipx
    and uv keep at the same path across an install) when that is what started it and it is still there, so tools
    and owners find it by its name (a process named "muxtower", not "python"); else `python -m muxtower`. Its
    arguments as they were."""
    argv = sys.argv if argv is None else argv
    python = python or sys.executable
    script = os.path.abspath(argv[0]) if argv and argv[0] else ""
    if _console_script(script):
        return [script, *argv[1:]]
    return [python, "-m", "muxtower", *argv[1:]]


def _console_script(path: str) -> bool:
    """An executable script with a `#!` line, not a Python file (`-m` gives argv[0] as `…/__main__.py`)."""
    if not path or path.endswith(".py") or not os.path.isfile(path) or not os.access(path, os.X_OK):
        return False
    try:
        with open(path, "rb") as f:
            return f.read(2) == b"#!"
    except OSError:
        return False


def _exec(argv: list[str]) -> None:
    os.execve(argv[0], argv, {**os.environ, RESTARTED_ENV: "1"})  # noqa: S606 - ourselves


def at_start(
    argv: list[str], prefix: str = sys.prefix, exec_: Callable[[list[str]], None] = _exec,
    wait: float = WAIT_SECONDS, grace: float = GRACE_SECONDS, sleep: Callable[[float], None] = time.sleep,
) -> None:  # fmt: skip
    """First of all in `muxtower serve`: an environment left half changed is put back, and this process starts again
    on it, once (the pointer went with the changed files). Exits when it must not run on what is there: says why, then
    waits, so that its service manager goes on starting it."""

    def give_up(why: str) -> NoReturn:
        _say(f"{why}: not starting")
        sleep(PAUSE_SECONDS)
        raise SystemExit(1)

    env = Path(prefix)
    pointer = env / POINTER
    if argv[1:2] != ["serve"] or not pointer.is_file():
        return
    work = Path(pointer.read_text().strip())
    marker = read(work)
    by_hand = f"by hand, once nothing installs there: {recovery(env, work)}"
    whole = (work / "snapshot").is_dir()
    if marker is None and whole:  # not known what still writes there, nor whether it was checked
        give_up(f"the last update was cut off, and its {work / MARKER} cannot be read; {by_hand}")
    if marker is None or not whole or marker.get("state") == INSTALLED:
        if marker is None or marker.get("state") != INSTALLED:
            _say("the last update was cut off, and there is no copy of the old version left: starting as it is")
        pointer.unlink(missing_ok=True)
        return
    if os.path.realpath(marker["prefix"]) != os.path.realpath(prefix):
        return  # a copy of that environment, made by hand: not the one it is about
    daemon = marker.get("daemon")
    if daemon and daemon["pid"] != os.getpid() and marker.get("boot") == boot() and _same(daemon):
        give_up("this muxtower is being updated by a daemon that runs, and its files change")
    if not _ended(marker, wait, grace):
        give_up(f"the install the last update started is still running, and could not be stopped; {by_hand}")
    try:
        restore(env, work)
    except OSError as exc:
        give_up(f"the last update was cut off, and putting the old version back failed ({exc}); {by_hand}")
    try:
        rolled_back(work)
    except OSError as exc:  # a full disk, say: the files are back all the same, which `settle` sees by itself
        _say(f"could not note in {work} that the old version is back: {exc}")
    _say(f"the update to {marker['version']} was cut off: {marker['from']} is back, starting again on it")
    exec_(self_command(argv))
