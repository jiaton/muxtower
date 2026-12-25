"""What project a folder belongs to, read from git on this machine: its origin remote (the same repository
cloned at other paths, or on other machines, is one project), else its repository's top folder (its
worktrees together), else the folder itself."""

import logging
import math
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace

from muxtower.teams.ports import Checkout

logger = logging.getLogger("muxtower.teams")

GIT_SECONDS = 3.0
KILL_SECONDS = 0.5  # for a git that was killed to be gone
WAIT_SECONDS = 2 * (GIT_SECONDS + KILL_SECONDS)  # the longest one read takes: two gits
LIST_SECONDS = 1.0
AT_ONCE = 4  # folders read at a time
CACHE_SECONDS = 120.0
RETRY_SECONDS = 30.0  # a folder git did not answer for is asked again, each time after twice as long
RETRY_MOST = 600.0


# The folder is a session's, so its repository's config is not ours to trust: nothing it names is run. Hooks
# and the filesystem monitor (a command git may start on a read) are turned off on the command line, which
# outranks the repository's config, and the machine's system-wide config is not read.
SAFE_CONFIG = ("-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null")
SAFE_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}  # C: its words are read


class Unread(Exception):
    """Git did not say: not in time (a disk that hangs), not let in, or not started. Nothing is known of the folder."""


# Each folder's git that a kill did not end (it waits on a disk): none other is started there until it is gone.
_stuck: dict[str, subprocess.Popen[str]] = {}
_stuck_lock = threading.Lock()
DENIED = ("Permission denied", "Operation not permitted")  # git exits as for "not a git repository"


def _git(cwd: str, *args: str) -> str | None:
    """What git says there; None: there is nothing (no repository, no such folder, nothing set). Unread: not known.
    Never longer than GIT_SECONDS and KILL_SECONDS: `subprocess.run` would wait without a limit for one it killed."""
    with _stuck_lock:
        if cwd in _stuck:
            raise Unread
    try:
        process = subprocess.Popen(  # noqa: S603 - argv list, no shell
            ["git", *SAFE_CONFIG, "-C", cwd, *args], text=True, errors="replace", env={**os.environ, **SAFE_ENV},  # noqa: S607
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )  # fmt: skip
    except (FileNotFoundError, PermissionError, ValueError):  # no git here; a path no folder can have
        return None
    except OSError as exc:  # no process or file to spare
        raise Unread from exc
    try:
        out, said = process.communicate(timeout=GIT_SECONDS)
    except subprocess.TimeoutExpired:
        _end(cwd, process)
        raise Unread from None
    if process.returncode == 0:
        return out.strip() or None
    refused = any(line.startswith("fatal:") and line.endswith(DENIED) for line in said.splitlines())
    if refused or process.returncode < 0:  # or ended by a signal
        raise Unread
    return None


def _end(cwd: str, process: subprocess.Popen[str]) -> None:
    process.kill()
    for pipe in (process.stdout, process.stderr):
        if pipe is not None:
            pipe.close()
    try:
        process.wait(KILL_SECONDS)
    except subprocess.TimeoutExpired:
        logger.warning("git does not end in %s: not asked there again until it does", cwd)
        with _stuck_lock:
            _stuck[cwd] = process
        threading.Thread(target=_reap, args=(cwd, process), name="git-reaper", daemon=True).start()


def _reap(cwd: str, process: subprocess.Popen[str]) -> None:
    process.wait()
    with _stuck_lock:
        _stuck.pop(cwd, None)


def remote_name(url: str) -> str:
    """A remote as a project name: its path without host, scheme or .git (`owner/repo`), so the ssh and
    https forms of one repository are the same project."""
    path = re.sub(r"^[a-z+]+://[^/]+/|^[^@/]+@[^:]+:", "", url.strip()).rstrip("/").removesuffix(".git")
    return path.strip("/") or url


def project_of(repo: str | None, remote: str | None, cwd: str) -> Checkout:
    """The one rule a project is worked out by, wherever git was read: its origin remote (`owner/repo`), else
    its repository's main folder's name, else (in no repository) the folder's own name."""
    if repo:
        return Checkout(remote, "git remote") if remote else Checkout(_last(repo) or repo, "git root")
    return Checkout(_last(cwd) or cwd, "folder")


def _last(path: str) -> str:
    return re.split(r"[\\/]", path.rstrip("/\\"))[-1]


def checkout(cwd: str) -> Checkout:
    """Blocking (git, bounded). For a folder on this machine: the innermost repository it lies in (a submodule is
    its own), the worktree it is in, and the repository's main folder, which all its worktrees share. The folder is
    never looked at in this process, which a disk that hangs would hold. Not `known`: git did not say."""
    try:
        return _read(cwd)
    except Unread:
        return replace(project_of(None, None, cwd), known=False)


def _read(cwd: str) -> Checkout:
    if not os.path.isabs(cwd):  # `-C ""` would be the daemon's own folder
        return project_of(None, None, cwd)
    told = _git(
        cwd, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir", "--abbrev-ref", "HEAD"
    )
    if told is None or len(lines := told.splitlines()) < 3:
        return project_of(None, None, cwd)
    root, common, head = lines[0], lines[1], lines[2]
    # A worktree's common dir is its main folder's .git; a submodule's lies in its parent's .git/modules.
    repo = os.path.dirname(common) if common.endswith("/.git") else root
    branch = None if head == "HEAD" else head  # detached
    url = _git(cwd, "config", "--get", "remote.origin.url")
    remote = remote_name(url) if url else None
    return replace(project_of(repo, remote, cwd), root=root, branch=branch, repo=repo, remote=remote)


@dataclass(frozen=True)
class _Kept:
    found: Checkout  # the last answer; not `known`: there was none yet
    due: float  # when it is read again
    failures: int  # how often in a row git did not say


class _Reading:
    def __init__(self) -> None:
        self.since = time.monotonic()
        self.done = threading.Event()
        self.missed = False  # somebody was answered without it


class CheckoutCache:
    """`checkout` per folder, read again after a while (a branch changes): every listing asks. Each read is on a thread
    of its own, one per folder and AT_ONCE in all; whoever asks waits for it only so long. A folder git did not answer
    for keeps its last answer, is asked again later and later, and is waited for by nobody."""

    def __init__(self, read: Callable[[str], Checkout] = checkout, seconds: float = CACHE_SECONDS) -> None:
        self.read = read
        self.seconds = seconds
        self.changed: Callable[[], None] = lambda: None  # an answer is not what was given out: listed anew
        self._lock = threading.Lock()
        self._known: dict[str, _Kept] = {}
        self._reading: dict[str, _Reading] = {}
        self._turns = threading.BoundedSemaphore(AT_ONCE)
        self._listing = threading.local()  # `until`: how long this thread's listing may wait

    def get(self, cwd: str) -> Checkout:
        """Blocking (git, when not known or old), WAIT_SECONDS at most; the last answer when there is no newer."""
        kept, reading = self._ask(cwd)
        if reading is None or (kept is not None and kept.failures):
            return self._answer(cwd, None)
        reading.done.wait(WAIT_SECONDS)
        return self._answer(cwd, reading)

    def listed(self, cwd: str) -> Checkout:
        """`get` for the lists: the last answer, however old, while a new one is read. Only a folder never read is
        waited for, LIST_SECONDS from when it was first asked for, no longer in all in one `listing`, and never again
        once somebody was answered without it."""
        kept, reading = self._ask(cwd)
        if kept is not None or reading is None or reading.missed:
            return self._answer(cwd, None)
        until = min(reading.since + LIST_SECONDS, getattr(self._listing, "until", math.inf))
        reading.done.wait(max(0.0, until - time.monotonic()))
        return self._answer(cwd, reading)

    @contextmanager
    def listing(self) -> Iterator[None]:
        """Around one list of many folders, in the thread that makes it."""
        self._listing.until = time.monotonic() + LIST_SECONDS
        try:
            yield
        finally:
            del self._listing.until

    def _ask(self, cwd: str) -> tuple[_Kept | None, _Reading | None]:
        """What is kept, and the read that is under way (begun now when one is due), if any."""
        with self._lock:
            kept, reading = self._known.get(cwd), self._reading.get(cwd)
            if reading is not None or (kept is not None and time.monotonic() < kept.due):
                return kept, reading
            reading = self._reading[cwd] = _Reading()
        try:
            threading.Thread(target=self._read, args=(cwd, reading), name="git-read", daemon=True).start()
        except RuntimeError:  # no thread to spare
            self._keep(cwd, reading, replace(project_of(None, None, cwd), known=False))
        return kept, reading

    def _answer(self, cwd: str, waited: _Reading | None) -> Checkout:
        with self._lock:
            if kept := self._known.get(cwd):
                return kept.found
            if waited is not None:
                waited.missed = True
        return replace(project_of(None, None, cwd), known=False)

    def _read(self, cwd: str, reading: _Reading) -> None:
        found = replace(project_of(None, None, cwd), known=False)
        try:
            with self._turns:
                found = self.read(cwd)
        except Exception:
            logger.exception("could not read git in a session's folder")
        finally:
            self._keep(cwd, reading, found)

    def _keep(self, cwd: str, reading: _Reading, found: Checkout) -> None:
        with self._lock:
            was = self._known.get(cwd)
            failures = 0 if found.known else (was.failures if was else 0) + 1
            wait = min(RETRY_SECONDS * 2 ** min(failures - 1, 10), RETRY_MOST) if failures else self.seconds
            shown = was.found if was and failures else found
            self._known[cwd] = _Kept(shown, time.monotonic() + wait, failures)
            del self._reading[cwd]
            news = shown != was.found if was else reading.missed and shown.known
        reading.done.set()
        if news:
            self.changed()
