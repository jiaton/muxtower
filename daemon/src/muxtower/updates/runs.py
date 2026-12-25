"""One update of this daemon by itself at a time, whoever asked: the hub's button (`installer.py`) or, on a node, its
hub's version (`nodes/update.py`).

The run (`runner.py`) happens in a thread; its state is kept (`update_run`) so the app can follow it and the new
process can say whether it worked: running the version it was to install, the run is done; else it failed. A failed
one says what that means for the next try, and how often that version failed so far, also across a restart. Its
working folder (`<state>/update/<run>`) goes once the new process has looked at it; a failed run's after a day."""

import asyncio
import logging
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from muxtower import __version__
from muxtower.errors import Conflict
from muxtower.infra.audit import AuditLog
from muxtower.updates import putback
from muxtower.updates.eligible import Eligibility
from muxtower.updates.install import Install
from muxtower.updates.models import Failure, RunState, UpdateRun
from muxtower.updates.ports import RunStore
from muxtower.updates.redact import redact
from muxtower.updates.runner import STOPPED, Outcome, Runner
from muxtower.updates.steps import plan

logger = logging.getLogger("muxtower.updates")

FAILED_KEPT = timedelta(days=1)
PRUNE_SECONDS = 3600.0
STOP_SECONDS = 15.0  # launchd kills a job 20 s after it asked it to stop
UNCHANGED_SECONDS = 2.0
OPEN = (RunState.FETCHING, RunState.INSTALLING, RunState.VERIFYING, RunState.RESTARTING)


@dataclass(frozen=True)
class Ask:
    version: str
    by: str
    eligible: Callable[[], tuple[Install, Eligibility]]  # blocking: with which tool, or why it cannot
    strict: bool = True  # never without PyPI's sha256 (`Runner.perform`)
    unwanted: Callable[[], str | None] = lambda: None  # why it is not to be installed any more
    failed: Callable[[UpdateRun], None] = lambda _run: None


class UpdateRuns:
    def __init__(
        self, install: Install, store: RunStore, work_root: Path, restart: Callable[[], None], audit: AuditLog,
        runner: Runner | None = None, installed: str = __version__,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        spawn: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:  # fmt: skip
        self.install = install
        self.store = store
        self.work_root = work_root
        self.restart = restart
        self.audit = audit
        self.runner = runner or Runner()
        self.installed = installed
        self.clock = clock
        self.spawn = spawn or self.in_a_thread
        self._lock = threading.Lock()
        self._running = False
        self._stopping = False
        self._over = threading.Event()  # no run is changing anything
        self._over.set()
        self._keeping = threading.Lock()
        self._unkept: UpdateRun | None = None  # how the run stands, while the database does not take it

    @staticmethod
    def in_a_thread(work: Callable[[], None]) -> None:
        threading.Thread(target=work, name="update", daemon=True).start()

    @property
    def running(self) -> bool:
        """Until it failed, or this process is replaced."""
        return self._running

    def last(self) -> UpdateRun | None:
        """The last run as it stands, also while the database does not take it (which is tried again here)."""
        with self._keeping:
            if (run := self._unkept) is None:
                return self.store.load()
            self._try_keep(run)
            return run.model_copy()

    def _keep(self, run: UpdateRun) -> None:
        """Never raises: a database locked for long, or a full disk, must not leave an update half done. What a new
        process needs to put the old version back is in the marker (`putback.py`), not here."""
        with self._keeping:
            self._try_keep(run.model_copy())

    def _try_keep(self, run: UpdateRun) -> None:
        try:
            self.store.save(run)
        except Exception as exc:  # noqa: BLE001 - see `_keep`
            if self._unkept is None or self._unkept.state != run.state:
                logger.warning("update: could not keep that it is %s: %s", run.state.value, redact(str(exc)))
            self._unkept = run
        else:
            self._unkept = None

    def _record(self, by: str, action: str, detail: str) -> None:
        try:
            self.audit.record(by, action, None, detail)
        except Exception as exc:  # noqa: BLE001 - see `_keep`
            logger.warning("update: could not write to the audit log (%s, %s): %s", action, detail, redact(str(exc)))

    def begin(self, ask: Ask, refuse: Callable[[UpdateRun | None], None] = lambda _last: None) -> UpdateRun:
        """Starts it, or raises Conflict. `refuse`: the asker's own reasons not to, given the last run."""
        with self._lock:
            last = self.last()
            if self._stopping:
                raise Conflict("this daemon is stopping")
            if self._running:
                raise Conflict(f"an update to {last.version if last else 'a newer version'} is already running")
            if putback.pointed(Path(self.install.prefix)) is not None:  # a copy of it now would be of half of each
                raise Conflict("the last update could not be undone: start muxtower again to put the old version back")
            refuse(last)
            before = last is not None and last.version == ask.version and last.state == RunState.FAILED
            run = UpdateRun(
                id=uuid.uuid4().hex[:12], version=ask.version, from_version=self.installed, state=RunState.FETCHING,
                started_at=self.clock(), by=ask.by, failures=last.failures if last and before else {},
            )  # fmt: skip
            with self._keeping:
                self.store.save(run)  # or it does not start
                self._unkept = None  # the one before
            self._running = True
            self._over.clear()
        self._record(ask.by, "update.install", f"{self.installed} -> {ask.version}")
        try:
            self.spawn(lambda: self._perform(run, ask))
        except Exception as exc:
            self._finish(run, RunState.FAILED, f"could not start it: {exc}", failure=Failure.NOTHING_CHANGED)
            self._release()
            raise
        return run

    def _release(self) -> None:
        """No run any more: another may start, and nothing waits for this one."""
        with self._lock:
            self._running = False
        self._over.set()

    def _perform(self, run: UpdateRun, ask: Ask) -> None:
        restarting = False
        try:
            outcome = self._outcome(run, ask)
            if outcome.error is None:
                run.state = RunState.RESTARTING
                self._keep(run)
                self._restart(run)
                restarting = True
            else:
                self._finish(run, RunState.FAILED, outcome.error, outcome.rolled_back, outcome.failure)
        finally:
            if not restarting:
                self._release()
        if not restarting:
            ask.failed(run)

    def _restart(self, run: UpdateRun) -> None:
        with self._lock:
            self._over.set()
            if self._stopping:  # its service stops it: it is the new version when it is started again
                logger.info("update: muxtower %s installed and checked", run.version)
                return
            logger.info("update: muxtower %s installed and checked; restarting", run.version)
            self.restart()  # the server stops, then `muxtower serve` execs itself (`infra/restart.py`)

    def _outcome(self, run: UpdateRun, ask: Ask) -> Outcome:
        self._tidy()
        try:
            work = self.work_root / run.id
            work.mkdir(parents=True, mode=0o700)
            install, allowed = ask.eligible()  # afresh: a setting changed since would send it elsewhere
            if allowed.cannot is not None:
                raise Conflict(allowed.cannot)
            steps = plan(install, allowed.tool, run.version, work, uv=allowed.uv)

            def phase(state: RunState) -> None:
                run.state = state
                self._keep(run)

            return self.runner.perform(install, steps, run.version, work, phase, ask.strict, ask.unwanted)
        except Conflict as exc:
            return Outcome(str(exc), failure=Failure.NOTHING_CHANGED)
        except Exception as exc:  # noqa: BLE001 - a run never ends without saying so
            logger.exception("update: unexpected failure")
            return Outcome(redact(f"unexpected: {type(exc).__name__}: {exc}"), failure=self._kind(run))

    def _kind(self, run: UpdateRun) -> Failure:
        """What a run that ended without a word means: whether it had begun to change the environment."""
        marked = (putback.read(self.work_root / run.id) or {}).get("state")
        return Failure.NOTHING_CHANGED if marked in (None, putback.FETCHING) else Failure.BAD_RELEASE

    def _finish(
        self, run: UpdateRun, state: RunState, error: str | None, rolled_back: bool = False,
        failure: Failure | None = None,
    ) -> None:  # fmt: skip
        run.failure = failure
        if failure is not None:
            run.failures = {**run.failures, failure.value: run.failures.get(failure.value, 0) + 1}
        run.state, run.finished_at, run.error, run.rolled_back = state, self.clock(), error, rolled_back
        self._keep(run)
        detail = run.version if error is None else f"{run.version}: {error[:200]}"
        self._record(run.by, f"update.{state.value}", detail)
        if error is not None:
            logger.warning("update to %s failed%s: %s", run.version, " (rolled back)" if rolled_back else "", error)

    def stop(self) -> None:
        """Blocking, first of all as the daemon stops: a service manager gives it only so long. Ends the step that
        runs; if it was changing the environment, waits for the old version to be back. What this does not get to
        is done by the next start (`putback.py`)."""
        with self._lock:
            self._stopping = True
        end = time.monotonic() + STOP_SECONDS
        while not self._over.is_set() and time.monotonic() < end:
            self.runner.stop()
            if self._over.wait(0.1):
                return
            if not self.runner.changing() and end - time.monotonic() < STOP_SECONDS - UNCHANGED_SECONDS:
                return  # still copying: nothing is changed, nor will be

    # --- after a restart, and tidying ------------------------------------------------------------

    def settle(self) -> None:
        """At start: a run that was restarting is done when this process runs its version; any other open one
        ended with the daemon (it stopped during the update)."""
        run = self.store.load()
        if run is not None and run.state in OPEN:
            work = self.work_root / run.id
            marked = (putback.read(work) or {}).get("state")
            restarting = run.state == RunState.RESTARTING or marked == putback.INSTALLED
            if restarting and self.installed == run.version:
                self._finish(run, RunState.DONE, None)
            elif restarting:
                self._finish(
                    run, RunState.FAILED, f"started again, but runs {self.installed}", False, Failure.BAD_RELEASE
                )
            else:
                whole = putback.pointed(Path(self.install.prefix)) is None
                back = marked == putback.ROLLED_BACK or (marked == putback.INSTALLING and whole)
                self._finish(run, RunState.FAILED, STOPPED, back, self._kind(run))
        prefix = Path(self.install.prefix)
        if self.install.prefix and prefix.is_dir() and putback.pointed(prefix) is None:
            putback.tidy(prefix)
        self.prune()

    def prune(self, keep: str | None = None) -> None:
        """A done run's folder at once, a failed one's after a day, any other's (an older run) now."""
        if not self.work_root.is_dir():
            return
        last, needed = self.last(), putback.pointed(Path(self.install.prefix))
        for folder in self.work_root.iterdir():
            if folder.name == keep or (needed is not None and folder.name == needed.name):
                continue
            if last is not None and folder.name == last.id:
                if self._running:
                    continue  # this process is running it
                if last.state == RunState.FAILED and last.finished_at and self.clock() - last.finished_at < FAILED_KEPT:
                    continue
            shutil.rmtree(folder, ignore_errors=True)

    async def run_loop(self) -> None:
        while True:
            await asyncio.sleep(PRUNE_SECONDS)
            await asyncio.to_thread(self._tidy)

    def _tidy(self) -> None:
        try:
            self.prune()
        except Exception as exc:  # noqa: BLE001 - again in an hour, or at the next run
            logger.warning("update: could not tidy the runs before: %s", redact(str(exc)))
