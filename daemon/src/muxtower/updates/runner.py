"""One update of this daemon's own environment (the hub's, or a node's), in phases, so that a failure leaves it
as it was:

1. fetch: every network step (the wheels, or uv's cache), before anything changes; the muxtower wheel's sha256
   checked against PyPI's;
2. snapshot: a real copy of the whole environment (site-packages, its scripts, pipx's or uv's record), once there
   is room for it (twice the environment's size free, before the fetch and again after it);
3. install, offline, in place;
4. verify: a fresh interpreter imports the new version, the dependency check finds nothing new, pipx's record says it;
5. on any failure in 3 or 4, the snapshot put back in place (no network needed, the old dependencies exactly).
   Stopped with its daemon in 3 or 4, too: at once by an ordinary stop (`stop`), else as it next starts (`putback.py`).

Between 3 and the restart the old process runs over new files: a module it imports lazily then is the new one's.
The window is kept short (an offline install, a 30 s check, then the restart). Every output kept is redacted."""

import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from muxtower import __version__
from muxtower.errors import Unavailable
from muxtower.updates import pipx_cache, putback
from muxtower.updates.install import PACKAGE, Install
from muxtower.updates.models import Failure, RunState
from muxtower.updates.putback import recovery as recovery
from muxtower.updates.redact import redact, tail
from muxtower.updates.steps import Plan, pin_file
from muxtower.updates.versions import not_on_index

logger = logging.getLogger("muxtower.updates")

FETCH_SECONDS = 300
INSTALL_SECONDS = 120
VERIFY_SECONDS = 30
# Never passed on: a checkout on PYTHONPATH (its muxtower, not the installed one), verbose output (it lists index
# URLs), pipx's cooldown (the owner asked for this version: it must not be left out as too new)
DROPPED = frozenset({"PYTHONPATH", "PIP_VERBOSE", "UV_VERBOSE", "PIPX_COOLDOWN"})
# The step starts once it is noted down, and never does if the daemon dies before that (its end of the pipe closes).
ONCE_NOTED = 'read -r _ && exec "$@" </dev/null'
STOPPED = "the daemon stopped during the update"
BROKEN = "putting the old version back failed too: the environment may be broken, run the command on the machine"

_MUXTOWER = re.compile(r"\bmuxtower[ =]+\S+", re.IGNORECASE)

RunCommand = Callable[[list[str], Mapping[str, str], float, Path], tuple[int, str]]


class StepFailed(Exception):
    """Its message is already redacted: it goes to the log, the API and the stored run as it is."""

    def __init__(self, message: str, failure: Failure = Failure.NOTHING_CHANGED) -> None:
        super().__init__(message)
        self.failure = failure  # before anything changed; after that it is always a bad release


@dataclass(frozen=True)
class Outcome:
    error: str | None = None  # None: installed and verified; the restart is next
    rolled_back: bool = False
    failure: Failure | None = None


def run_command(argv: list[str], extra: Mapping[str, str], timeout: float, cwd: Path) -> tuple[int, str]:
    """Runs one step, output captured (never streamed, never verbose), killed with what it started past `timeout`.
    `cwd`: the run's folder, whose marker says which process group runs."""
    env = {k: v for k, v in os.environ.items() if k not in DROPPED}
    if extra.get("PIP_CONFIG_FILE") == os.devnull:  # a step that takes none of the owner's pip settings
        env = {k: v for k, v in env.items() if not k.startswith("PIP_")}
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
    env[putback.RUN_ENV] = cwd.name
    env.update(extra)
    process = subprocess.Popen(  # noqa: S603 - argv from the plan; the shell only waits, then becomes it
        ["/bin/sh", "-c", ONCE_NOTED, "sh", *argv], cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, start_new_session=True,
    )  # fmt: skip
    try:
        putback.stepping(cwd, process.pid)
        out, _ = process.communicate("go\n", timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise
    finally:
        if process.returncode is not None:
            putback.stepping(cwd, None)
    return process.returncode, out or ""


def env_size(root: Path) -> int:
    total = 0
    for folder, _, files in os.walk(root):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                continue
    return total


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class Runner:
    def __init__(
        self,
        run: RunCommand = run_command,
        digests: Callable[[str], dict[str, str]] | None = None,  # version -> {wheel file name: sha256}
        free: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
        size: Callable[[Path], int] = env_size,
    ) -> None:
        self.run = run
        self.digests = digests or (lambda _version: {})
        self.free = free
        self.size = size
        self._lock = threading.Lock()
        self._stopping = False
        self._work: Path | None = None

    def stop(self) -> None:
        """The daemon stops: no step starts any more, and the one that runs is ended. `perform` then puts the old
        version back. To be called until `perform` is over (a step may be just starting)."""
        with self._lock:
            self._stopping = True
            work = self._work
        if work is not None:
            putback.stop_step(work)

    def changing(self) -> bool:
        """Whether the environment is not as it was, nor whole and checked."""
        work = self._work
        return work is not None and (putback.read(work) or {}).get("state") == putback.INSTALLING

    def _going_on(self) -> None:
        with self._lock:
            if self._stopping:
                raise StepFailed(STOPPED)

    def perform(
        self, install: Install, plan: Plan, version: str, work: Path, phase: Callable[[RunState], None],
        strict: bool = True, unwanted: Callable[[], str | None] = lambda: None,
    ) -> Outcome:  # fmt: skip
        """`strict`: never without PyPI's sha256; else, with PyPI out of reach, what the owner's index gave is taken.
        `unwanted`: asked last before anything changes, why it is not to be installed any more."""
        prefix = Path(install.prefix)
        try:
            putback.begin(work, prefix, __version__, version)
            self._work = work
            phase(RunState.FETCHING)
            need = 2 * self.size(prefix)  # the copy, and the install beside it
            self._room(work, need, "")
            pin_file(work, version)
            before = self._problems(plan, work)
            self._step(plan.fetch, plan.fetch_env, FETCH_SECONDS, work, "downloading", version)
            if plan.wheels is not None:
                self._check_digest(plan.wheels, version, strict)
            self._room(work, need, " after the download")  # what it took (wheels, uv's cache, its stage) is gone
            phase(RunState.INSTALLING)
            shutil.copytree(prefix, work / "snapshot.part", symlinks=True)
            os.sync()  # whole on the disk before it has the name of a whole one
            os.rename(work / "snapshot.part", work / "snapshot")
            self._going_on()
            if (why := unwanted()) is not None:
                raise StepFailed(why)
            change = None
            if plan.pipx_record is not None and plan.install_env.get("UV_OFFLINE") == "1":
                change = pipx_cache.prepare(plan.pipx_record, __version__, work / "snapshot")
            logger.warning(
                "update: if muxtower does not come back, put the old version back: %s", putback.recovery(prefix, work)
            )
            putback.changing(work)
            if change is not None:
                try:
                    change.apply()
                except OSError:
                    # The atomic replace never happened. Restoring a stale copy would undo someone else's edit.
                    putback.unchanged(prefix, work)
                    raise
        except StepFailed as exc:
            return Outcome(STOPPED if self._stopping else str(exc), failure=exc.failure)
        except OSError as exc:
            return Outcome(redact(f"before installing: {exc}"), failure=Failure.NOTHING_CHANGED)
        try:
            self._step(plan.install, plan.install_env, INSTALL_SECONDS, work, "installing")
            if change is not None:
                pipx_cache.restore(change.path, version)
            phase(RunState.VERIFYING)
            self._verify(plan, install, version, work, before)
            with self._lock:  # stopped in the last check: what it said is not to be trusted
                if self._stopping:
                    raise StepFailed(STOPPED)
                putback.installed(work)
        except Exception as exc:  # noqa: BLE001 - whatever it was: what is there now was not checked
            if not isinstance(exc, StepFailed | OSError):
                logger.exception("update: unexpected failure")
            error = str(exc) if isinstance(exc, StepFailed) else redact(f"installing: {type(exc).__name__}: {exc}")
            error = STOPPED if self._stopping else error
            restored = self._restore(prefix, work)
            error = error if restored else f"{error}; {BROKEN}"
            return Outcome(error, rolled_back=restored, failure=Failure.BAD_RELEASE)
        return Outcome()

    # --- the steps -------------------------------------------------------------------------------

    def _step(
        self, argv: list[str], extra: Mapping[str, str], timeout: float, work: Path, what: str, version: str = ""
    ) -> str:
        """`version`: the one it downloads, which its index may not list yet (told from all it said)."""
        self._going_on()
        try:
            code, out = self.run(argv, extra, timeout, work)
        except subprocess.TimeoutExpired:
            raise StepFailed(f"{what} took longer than {int(timeout)} s") from None
        except OSError as exc:
            raise StepFailed(redact(f"{what}: {exc}")) from None
        if code != 0:
            said = tail(out)
            logger.warning("update: %s failed (exit %d): %s", what, code, said)
            not_yet = version and not_on_index(out, version)
            raise StepFailed(
                f"{what} failed: {said}" if said else f"{what} failed (exit {code})",
                Failure.NOT_LISTED if not_yet else Failure.NOTHING_CHANGED,
            )
        return out

    def _room(self, work: Path, need: int, when: str) -> None:
        free = self.free(work)
        if free < need:
            raise StepFailed(f"not enough disk space{when}: {free >> 20} MB free, {need >> 20} MB needed")

    def _check_digest(self, wheels: Path, version: str, strict: bool) -> None:
        files = sorted(wheels.glob(f"{PACKAGE}-{version}-*.whl"))
        if not files:
            raise StepFailed(f"the download has no {PACKAGE} {version} wheel")
        try:
            expected = self.digests(version)
        except Unavailable as exc:
            if not strict:
                said = "update: PyPI is out of reach: going on with muxtower %s without checking its sha256 (%s)"
                logger.warning(said, version, redact(str(exc)))
                return
            raise StepFailed(redact(f"could not check the download against PyPI: {exc}")) from None
        for wheel in files:
            if wheel.name not in expected:  # a release is on the index a little before it is in this list
                logger.warning("update: PyPI does not list %s yet", wheel.name)
                said = f"PyPI does not list {wheel.name} yet, so it could not be checked: try again later"
                raise StepFailed(said, Failure.NOT_LISTED)
            if expected[wheel.name] != _sha256(wheel):
                logger.error("update: %s does not match the sha256 PyPI gives for it", wheel.name)
                raise StepFailed(f"the downloaded {wheel.name} does not match PyPI's sha256", Failure.BAD_RELEASE)

    def _problems(self, plan: Plan, work: Path) -> set[str]:
        """What the dependency check says, muxtower's own version left out (a problem it had stays the same one)."""
        try:
            code, out = self.run(plan.check, plan.check_env, VERIFY_SECONDS, work)
        except (OSError, subprocess.TimeoutExpired):
            return {"the dependency check did not run"}
        if code == 0:
            return set()
        return {_MUXTOWER.sub("muxtower *", redact(line.strip())) for line in out.splitlines() if line.strip()}

    def _verify(self, plan: Plan, install: Install, version: str, work: Path, before: set[str]) -> None:
        out = self._step(plan.verify, {}, VERIFY_SECONDS, work, "checking the new version")
        said = (out.strip().splitlines() or [""])[-1].strip()
        if said != version:
            raise StepFailed(f"the environment runs {said or 'nothing'} after installing {version}")
        cli = self._step(plan.cli, {}, VERIFY_SECONDS, work, "running the new muxtower command")
        if f"muxtower {version}" not in cli:
            raise StepFailed(f"the new muxtower command says {tail(cli, 120) or 'nothing'}, not {version}")
        new = self._problems(plan, work) - before
        if new:
            raise StepFailed("the dependency check found: " + "; ".join(sorted(new))[:400])
        if plan.pipx_record is not None:
            try:
                recorded = json.loads(plan.pipx_record.read_text())["main_package"]["package_version"]
            except (OSError, ValueError, KeyError, TypeError):
                recorded = None
            if recorded != version:
                raise StepFailed(f"pipx's record says {recorded or 'nothing'}, not {version}")

    def _restore(self, prefix: Path, work: Path) -> bool:
        try:
            putback.restore(prefix, work)
        except Exception as exc:  # noqa: BLE001 - said, with what to do by hand
            logger.error("update: putting the old version back failed: %s", redact(str(exc)))
            return False
        try:
            putback.rolled_back(work)
        except OSError as exc:  # a full disk, say: the files are back all the same
            logger.warning("update: could not note that the old version is back: %s", redact(str(exc)))
        logger.warning("update: the old version was put back")
        return True
