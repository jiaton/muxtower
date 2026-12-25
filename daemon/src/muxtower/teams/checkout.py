"""What project a folder belongs to, read from git on this machine: its origin remote (the same repository
cloned at other paths, or on other machines, is one project), else its repository's top folder (its
worktrees together), else the folder itself."""

import logging
import math
import os
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace

from muxtower.infra.bounded import LONGEST, NoCommand, Unread, run
from muxtower.teams.ports import Checkout

logger = logging.getLogger("muxtower.teams")

WAIT_SECONDS = 2 * LONGEST  # the longest one read takes: two gits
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


DENIED = ("Permission denied", "Operation not permitted")  # git exits as for "not a git repository"
NOT_THERE = ("No such file or directory", "Not a directory")


class _Gone(Exception):
    """There is no such folder."""


def _git(cwd: str, *args: str) -> str | None:
    """What git says there; None: there is nothing (no repository, nothing set, no git). Unread: not known."""
    try:
        done = run(cwd, ["git", *SAFE_CONFIG, "-C", cwd, *args], {**os.environ, **SAFE_ENV})
    except (NoCommand, ValueError):  # a path no folder can have
        return None
    if done.returncode == 0:
        return done.stdout.strip() or None
    fatal = [line for line in done.stderr.splitlines() if line.startswith("fatal:")]
    if any(line.endswith(DENIED) for line in fatal):
        raise Unread
    if any(line.startswith("fatal: cannot change to ") and line.endswith(NOT_THERE) for line in fatal):
        raise _Gone
    return None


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
    except _Gone:
        return replace(project_of(None, None, cwd), gone=True)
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
    """`checkout` per folder, read again after a while (a branch changes): every listing asks. Read by
    threads of its own, one read per folder and AT_ONCE in all; who asks waits only so long. A folder git did not answer
    for keeps its last answer, is asked again later and later, and is waited for by nobody."""

    def __init__(self, read: Callable[[str], Checkout] = checkout, seconds: float = CACHE_SECONDS) -> None:
        self.read = read
        self.seconds = seconds
        self.changed: Callable[[], None] = lambda: None  # an answer is not what was given out: listed anew
        self._lock = threading.Lock()
        self._known: dict[str, _Kept] = {}
        self._reading: dict[str, _Reading] = {}
        self._queue: deque[str] = deque()  # to be read
        self._readers = 0  # threads that read them: AT_ONCE at most, none when there is nothing to read
        self._told, self._untold = -math.inf, False  # when `changed` was last called; whether it has yet to be
        self._listing = threading.local()  # `until`: how long this thread's listing may wait

    def get(self, cwd: str, fresh: bool = False) -> Checkout:
        """Blocking (git, when not known or old, or `fresh`), WAIT_SECONDS at most; the last answer when there is no
        newer."""
        kept, reading = self._ask(cwd, fresh, first=True)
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

    def gone(self, cwd: str, now: bool = False) -> bool:
        """Whether there is no such folder, as `listed`, or as it is `now`. Not known: no."""
        return not os.path.isabs(cwd) or (self.get(cwd, fresh=True) if now else self.listed(cwd)).gone

    def _ask(self, cwd: str, fresh: bool = False, first: bool = False) -> tuple[_Kept | None, _Reading | None]:
        """What is kept, and the read that is under way (asked for now when one is due), if any. `first`: before
        those the lists asked for."""
        with self._lock:
            kept, reading = self._known.get(cwd), self._reading.get(cwd)
            again = fresh and kept is not None and not kept.failures
            if reading is not None and first and cwd in self._queue:
                self._queue.remove(cwd)
                self._queue.appendleft(cwd)
            if reading is not None or (kept is not None and not again and time.monotonic() < kept.due):
                self._start_reader()
                return kept, reading
            reading = self._reading[cwd] = _Reading()
            (self._queue.appendleft if first else self._queue.append)(cwd)
            self._start_reader()
        return kept, reading

    def _start_reader(self) -> None:
        """Under the lock."""
        if self._readers >= AT_ONCE or not self._queue:
            return
        try:
            threading.Thread(target=self._read_queue, name="git-read", daemon=True).start()
            self._readers += 1
        except RuntimeError:  # no thread to spare: another reader takes it, or the next to ask starts one
            logger.warning("no thread to read git with")

    def _answer(self, cwd: str, waited: _Reading | None) -> Checkout:
        with self._lock:
            if kept := self._known.get(cwd):
                return kept.found
            if waited is not None:
                waited.missed = True
        return replace(project_of(None, None, cwd), known=False)

    def _read_queue(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._readers -= 1
                    return
                cwd = self._queue.popleft()
                reading = self._reading[cwd]
            found = replace(project_of(None, None, cwd), known=False)
            try:
                found = self.read(cwd)
            except Exception:
                logger.exception("could not read git in a session's folder")
            self._keep(cwd, reading, found)

    def _keep(self, cwd: str, reading: _Reading, found: Checkout) -> None:
        with self._lock:
            was = self._known.get(cwd)
            failures = 0 if found.known else (was.failures if was else 0) + 1
            wait = min(RETRY_SECONDS * 2 ** min(failures - 1, 10), RETRY_MOST) if failures else self.seconds
            shown = was.found if was and failures else found
            self._known[cwd] = _Kept(shown, time.monotonic() + wait, failures)
            del self._reading[cwd]
            self._untold |= shown != was.found if was else reading.missed and shown.known
            # Many at once (the first list) are told together, once a second.
            tell = self._untold and (not self._reading or time.monotonic() - self._told >= LIST_SECONDS)
            if tell:
                self._told, self._untold = time.monotonic(), False
        reading.done.set()
        if tell:
            try:
                self.changed()
            except Exception:  # what is told never ends the reader
                logger.exception("telling of a folder read anew failed")
