"""The hub updating itself from the app: "Update to X" on its machine page.

Who: any paired device but the local CLI's token (an agent on this machine can read that file; refusing it only
stops a one-line restart, it is no security boundary: such an agent can pair a device of its own, audited).
The protection is the pin: the only release it installs is the one the hub itself announced as newer than the
one it runs, read from PyPI (`UpdateCheck.latest`); the request names nothing else, and never a downgrade.
Never on a node (it follows its hub) or a source checkout; never with an install it cannot update in place
(`eligible.py`). One run at a time, and a minute after a failed one.

The run itself: `runs.py`."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from muxtower import __version__
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.errors import Conflict
from muxtower.infra.audit import AuditLog
from muxtower.updates.eligible import Eligibility
from muxtower.updates.install import Install
from muxtower.updates.models import Available, RunState, UpdateRun
from muxtower.updates.ports import RunStore
from muxtower.updates.runner import Runner
from muxtower.updates.runs import FAILED_KEPT, OPEN, Ask, UpdateRuns
from muxtower.updates.service import CHANGES_URL, UpdateCheck
from muxtower.updates.versions import newer

DONE_SHOWN = timedelta(minutes=10)
RETRY_AFTER = timedelta(seconds=60)
CANNOT_KEPT = timedelta(seconds=60)


class HubInstaller(UpdateRuns):
    def __init__(
        self, check: UpdateCheck, install: Install, store: RunStore, work_root: Path, restart: Callable[[], None],
        audit: AuditLog, eligibility: Callable[[], Eligibility], is_node: Callable[[], bool], source: bool,
        runner: Runner | None = None, installed: str = __version__,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        spawn: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:  # fmt: skip
        super().__init__(install, store, work_root, restart, audit, runner, installed, clock, spawn)
        self.check = check
        self._eligibility = eligibility
        self.is_node = is_node
        self.source = source
        self._eligible: tuple[Eligibility, datetime] | None = None  # and when it was read

    def eligible(self) -> Eligibility:
        """What the app is shown, at each look: a yes is kept (reading it may ask `pipx --version`), a no is read again
        after a while, as its reason may have been mended. `start` reads it afresh."""
        if self._eligible is not None:
            found, read = self._eligible
            if found.cannot is None or self.clock() - read < CANNOT_KEPT:
                return found
        return self._read_eligible()

    def _read_eligible(self) -> Eligibility:
        found = self._eligibility()
        self._eligible = found, self.clock()
        return found

    # --- what the app reads ----------------------------------------------------------------------

    def available(self) -> Available | None:
        if self.source or self.is_node():
            return None
        latest = self.check.latest()
        if latest is None:
            return None
        cannot = self.eligible().cannot
        return Available(
            latest=latest, can_install=cannot is None, cannot_install=cannot, commands=list(self.install.commands),
            changes_url=CHANGES_URL,
        )  # fmt: skip

    def run(self) -> UpdateRun | None:
        run = self.store.load()
        if run is None or run.state in OPEN:
            return run
        shown = DONE_SHOWN if run.state == RunState.DONE else FAILED_KEPT
        return run if run.finished_at is None or self.clock() - run.finished_at < shown else None

    # --- starting one ----------------------------------------------------------------------------

    def start(self, version: str, device: str) -> UpdateRun:
        if device == CLI_TOKEN_NAME:
            raise Conflict("update from the app, or run the command on this machine")
        if self.source:
            raise Conflict("this daemon runs from a source checkout: update it with git")
        if self.is_node():
            raise Conflict("a joined computer follows its hub's version")
        cannot = self._read_eligible().cannot

        def refuse(last: UpdateRun | None) -> None:
            latest = self.check.latest()
            if latest is None or not newer(latest, self.installed):
                raise Conflict(f"nothing to update: {self.installed} is the newest release known")
            if version != latest:
                raise Conflict(f"{latest} is the newest release now, not {version}")
            if cannot is not None:
                raise Conflict(cannot)
            failed = last.finished_at if last and last.state == RunState.FAILED else None
            if failed is not None and self.clock() - failed < RETRY_AFTER:
                raise Conflict("the last update failed a moment ago: try again in a minute")

        return self.begin(Ask(version, device, lambda: (self.install, self._eligibility())), refuse)
