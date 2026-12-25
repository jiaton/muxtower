"""A command that looks at a folder which may hang (a drive that is gone, a window macOS waits on): never waited for
longer than its time. `subprocess.run` is no such thing: it kills one that took too long, then waits without a limit for
it to end, which one that waits on a disk may never do. Such a one is left to a reaper, and nothing else is started for
its folder until it is gone."""

import logging
import subprocess
import threading
from collections.abc import Mapping, Sequence

logger = logging.getLogger("muxtower.bounded")

SECONDS = 3.0
KILL_SECONDS = 0.5  # for one that was killed to be gone
LONGEST = SECONDS + KILL_SECONDS

_stuck: dict[str, list[subprocess.Popen[str]]] = {}  # by folder: what a kill did not end
_lock = threading.Lock()


class Unread(Exception):
    """It did not say: not in time, not let in, or not started. Nothing is known of the folder."""


class NoCommand(Exception):
    """There is no such command here."""


def run(folder: str, argv: Sequence[str], env: Mapping[str, str]) -> subprocess.CompletedProcess[str]:
    """Blocking, LONGEST at most. Unread, NoCommand; ValueError: `argv` holds what no path can."""
    with _lock:
        if folder in _stuck:
            raise Unread
    try:
        process = subprocess.Popen(  # noqa: S603 - argv list, no shell
            argv, text=True, errors="replace", env=env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )  # fmt: skip
    except (FileNotFoundError, PermissionError) as exc:
        raise NoCommand from exc
    except OSError as exc:  # no process or file to spare
        raise Unread from exc
    try:
        out, said = process.communicate(timeout=SECONDS)
    except subprocess.TimeoutExpired:
        _end(folder, process)
        raise Unread from None
    if process.returncode < 0:  # ended by a signal
        raise Unread
    return subprocess.CompletedProcess(argv, process.returncode, out, said)


def _end(folder: str, process: subprocess.Popen[str]) -> None:
    process.kill()
    for pipe in (process.stdout, process.stderr):
        if pipe is not None:
            pipe.close()
    try:
        process.wait(KILL_SECONDS)
    except subprocess.TimeoutExpired:
        logger.warning("what looks at %s does not end: nothing is asked there until it does", folder)
        with _lock:
            _stuck.setdefault(folder, []).append(process)
        threading.Thread(target=_reap, args=(folder, process), name="reaper", daemon=True).start()


def _reap(folder: str, process: subprocess.Popen[str]) -> None:
    process.wait()
    with _lock:
        left = [p for p in _stuck.pop(folder, []) if p is not process]
        if left:
            _stuck[folder] = left
