"""Keeping nodes on their hub's version. Releases are published to PyPI; daemons only tell each other
which version they run.

On every link the hub says its version (event `hub`), before it refuses a node whose protocol it does
not speak. Such a node must update: it installs the hub's version the way the hub updates itself (`updates/runs.py`:
fetched first, the environment copied, installed offline, checked, put back on any failure), then starts again on it,
the same pid, so a service manager sees no exit. A node that is only older is told so (`muxtower`, the app's Settings ›
Machines) and with `hub.update = "always"` updates itself too; `"never"` only tells. A source checkout installs
nothing, nor does a muxtower outside an environment of its own (`updates/eligible.not_its_own`: Homebrew's keg, the
system's Python or a `--user` install, a container, an environment it may not write): nothing is installed into the
system unasked, so it only tells, with the command to run, and never retries.

A failed update is tried again while the hub still runs that version, how soon by what failed (`Failure`), counted in
the kept run, so a restart that comes up on the old version does not install and restart at once again:
- the index, or PyPI's list, does not have it yet (served minutes after it is published): 1, 2, then 4 minutes
  (NOT_YET_SECONDS), then every RETRY_SECONDS;
- nothing changed (the network, the disk): every RETRY_SECONDS;
- a bad release (it did not install, pass its checks or start): BAD_SECONDS, the last one on and on.

The sha256 PyPI gives is checked when PyPI answers. Out of reach (a node with only a mirror), the owner's own index is
trusted, as it always was, with a warning."""

import importlib.metadata
import json
import logging
import os
import site
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import muxtower
from muxtower import __version__
from muxtower.errors import Conflict
from muxtower.nodes.by_hand import InstallFacts, UpdateByHand, by_hand
from muxtower.updates.eligible import Eligibility, node_eligibility, not_its_own
from muxtower.updates.install import Install, detect
from muxtower.updates.models import Failure, RunState, UpdateRun
from muxtower.updates.runs import Ask, UpdateRuns
from muxtower.updates.versions import newer

logger = logging.getLogger("muxtower.update")

Policy = Literal["always", "incompatible", "never"]
RETRY_SECONDS = 600.0
NOT_YET_SECONDS = (60.0, 120.0, 240.0)  # after each "not on the index yet", the next try; then RETRY_SECONDS
BAD_SECONDS = (600.0, 3600.0, 86_400.0)  # after each bad release, the next try; then the last of them
BY = "hub"  # who asked, in the kept run and the audit log


def from_source() -> bool:
    """Run from a checkout (an editable install), not a release."""
    try:
        raw = importlib.metadata.distribution("muxtower").read_text("direct_url.json")
    except importlib.metadata.PackageNotFoundError:
        return True
    try:
        return bool(json.loads(raw or "{}").get("dir_info", {}).get("editable"))
    except ValueError:
        return False


def user_install() -> bool:
    """Whether this muxtower was installed with `pip install --user`."""
    folder = os.path.realpath(site.getusersitepackages())
    return os.path.realpath(muxtower.__file__ or "").startswith(folder + os.sep)


class Updater:
    def __init__(self, policy: Policy = "incompatible", version: str = __version__) -> None:
        self.policy = policy
        self.version = version
        self.hub: str | None = None  # the hub's version, as it last said
        self.source = from_source()
        self.installed = detect(sys.prefix, sys.executable)
        # why this node may not install into the environment it runs from: updated by hand, never by itself
        self.not_its_own = not_its_own(self.installed, base_prefix=sys.base_prefix)
        self._told: str | None = None  # the hub's version last logged as one to install by hand
        self.runs: UpdateRuns | None = None  # what runs an update here (`app.py`); None: nothing is installed
        self.eligible: Callable[[], tuple[Install, Eligibility]] = lambda: node_eligibility(
            self.installed, base_prefix=sys.base_prefix, work=self.runs.work_root if self.runs else Path("/")
        )
        self.clock = time.monotonic
        self._cannot: tuple[str, float] | None = None  # the version no tool was found for, and when it was looked for

    @property
    def available(self) -> str | None:
        """The hub's version, when it is a later one than this."""
        return self.hub if newer(self.hub, self.version) else None

    def facts(self) -> InstallFacts | None:
        """How this muxtower was installed, for the hub to say how to update it."""
        try:
            return InstallFacts(
                kind=self.installed.kind, where=self.not_its_own.where if self.not_its_own else None,
                python=self.installed.python, user=user_install(), source=self.source,
            )  # fmt: skip
        except ValueError:  # an interpreter's path that cannot be shown: said in words instead
            return None

    @property
    def how(self) -> UpdateByHand | None:
        """How to update this muxtower by hand to the hub's version, when that is a later one."""
        return by_hand(self.facts(), self.available) if self.available else None

    def hear(self, data: Any) -> None:
        """The hub said its version."""
        if isinstance(data, dict) and isinstance(data.get("version"), str):
            self.hub = data["version"]
        if self.policy == "always" and self.available and not self.source and self._told != self.hub:
            if self.not_its_own is not None:
                self._told = self.hub
                logger.warning("not updating muxtower by itself: %s", self._by_hand())

    @property
    def follows(self) -> bool:
        """Whether this node installs the hub's version by itself, at once or later."""
        return self.policy == "always" and self._may()

    def _may(self) -> bool:
        return self.available is not None and not self.source and self.not_its_own is None

    def heard(self) -> str | None:
        """Blocking. The version to install now, if this node always follows its hub."""
        return self._target() if self.follows else None

    def refused(self) -> str | None:
        """Blocking. The hub does not speak this node's protocol: the version to install now, if it may."""
        return self._target() if self.policy != "never" and self._may() else None

    def _target(self) -> str | None:
        target = self.available
        if target is None or (self.runs is not None and self.runs.running):
            return None
        if self._cannot is not None and self._cannot[0] == target:
            if self.clock() - self._cannot[1] < RETRY_SECONDS:
                return None
        last = self._failure(target)
        if last is None or last.finished_at is None or self.runs is None:
            return target
        since = (self.runs.clock() - last.finished_at).total_seconds()
        return target if since < 0 or since >= self.retry_after(last) else None  # below 0: the clock was put back

    def _failure(self, version: str | None) -> UpdateRun | None:
        """The last run, if it failed on that version."""
        last = self.runs.last() if self.runs is not None else None
        return last if last and last.version == version and last.state == RunState.FAILED else None

    @staticmethod
    def retry_after(run: UpdateRun) -> float:
        """How long after a failed run its version is tried again."""
        failure = run.failure or Failure.BAD_RELEASE
        times = max(1, run.failures.get(failure.value, 1))
        if failure == Failure.NOT_LISTED:
            return NOT_YET_SECONDS[times - 1] if times <= len(NOT_YET_SECONDS) else RETRY_SECONDS
        return BAD_SECONDS[min(times, len(BAD_SECONDS)) - 1] if failure == Failure.BAD_RELEASE else RETRY_SECONDS

    def ask(self, version: str, unwanted: Callable[[], str | None]) -> Ask:
        return Ask(version, BY, self.eligible, strict=False, unwanted=unwanted, failed=self._say_next)

    def install(self, version: str, unwanted: Callable[[], str | None] = lambda: None) -> None:
        """Blocking until it is started: installs that version and starts again on it, in a thread of its own; on
        failure, stays as it is. Refused, with the command to run, outside an environment of its own or without the
        tool it needs. `unwanted`: asked before anything changes, why this node no longer follows that hub."""
        if self.runs is None:
            return
        cannot = self.not_its_own.why if self.not_its_own is not None else self.eligible()[1].cannot
        if cannot is not None:
            self._cannot = (version, self.clock())
            told = by_hand(self.facts(), version).said()
            logger.warning("not installing muxtower %s by itself: %s: %s", version, cannot, told)
            return
        try:
            self.runs.begin(self.ask(version, unwanted))
        except Conflict as exc:
            self._cannot = (version, self.clock())
            logger.warning("not installing muxtower %s now: %s", version, exc)
            return
        logger.info("installing muxtower %s, the hub's version", version)

    def _say_next(self, run: UpdateRun) -> None:
        wait, times = self.retry_after(run) / 60, run.failures.get(Failure.NOT_LISTED.value, 0)
        if run.failure != Failure.NOT_LISTED:
            logger.warning("muxtower %s: trying again in %g min", run.version, wait)
            return
        again = f"retry {times} of {len(NOT_YET_SECONDS)} in {wait:g} min"
        again = again if times <= len(NOT_YET_SECONDS) else f"trying again every {wait:g} min"
        logger.warning("muxtower %s is not on the index yet (just released?): %s", run.version, again)

    def failed(self) -> str | None:
        """Blocking. Why this node's own update to the hub's version failed, if the last one did. Only to be shown:
        nothing when it cannot be read now."""
        try:
            last = self._failure(self.available) if self.available else None
        except Exception as exc:  # noqa: BLE001 - a locked database must not hide the rest of the status
            logger.warning("could not read how the last update went: %s", exc)
            return None
        return last.error if last is not None else None

    def advice(self) -> str:
        """Blocking. What to do when the hub refused this node's protocol."""
        if self.how is None:
            return f"the hub runs an older muxtower ({self.hub or 'unknown'}): update the hub"
        if self.runs is not None and self.runs.running:
            return f"the hub runs muxtower {self.hub}: updating to it now"
        why = f" (updating by itself failed: {failed[:300]})" if (failed := self.failed()) else ""
        return f"{self._by_hand()}{why}"

    def _by_hand(self) -> str:
        return f"the hub runs muxtower {self.hub}: {self.how.said() if self.how else ''}"
