"""A fresh ephemeral fork per question. Only the final answer leaves this process boundary."""

import os
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

from muxtower.agents.home import shipped_spec
from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.errors import Unavailable
from muxtower.infra.procfs import OWN_FORKS
from muxtower.runtimes.spec import RuntimeConfig
from muxtower.side_chat.adapters import ADAPTERS, NETWORK_ENV, NotSignedIn, Place

__all__ = ["NETWORK_ENV", "CliSideChatRunner"]

TIMEOUT = 120
GRACE = 3.0  # from asking a fork to stop to killing it: asked, it takes its own process files away
MAX_OUTPUT = 2 * 1024 * 1024


def _signal(child: subprocess.Popen[bytes], sign: int) -> None:
    with suppress(ProcessLookupError, PermissionError):  # macOS: EPERM for a group of zombies
        os.killpg(child.pid, sign)


def _stop(child: subprocess.Popen[bytes]) -> None:
    """Its whole group (it leads one of its own): asked first, killed once `GRACE` is over."""
    if child.poll() is None:
        _signal(child, signal.SIGTERM)
        with suppress(subprocess.TimeoutExpired):
            child.wait(GRACE)
    _signal(child, signal.SIGKILL)  # it, or what it left
    child.wait()


class CliSideChatRunner:
    def __init__(self, machine: str = "this machine", env: Mapping[str, str] = os.environ) -> None:
        self.machine = machine
        self.env = env
        self._running: set[subprocess.Popen[bytes]] = set()
        self._closed = False
        self._lock = threading.Lock()

    def close(self) -> None:
        """Blocking, a few seconds at most. The daemon stops: no question goes on without it, and none starts."""
        with self._lock:
            self._closed = True
            running = list(self._running)
        for child in running:
            _signal(child, signal.SIGTERM)
        deadline = time.monotonic() + GRACE
        for child in running:
            with suppress(subprocess.TimeoutExpired):
                child.wait(max(0.0, deadline - time.monotonic()))
            if child.returncode is None:
                _signal(child, signal.SIGKILL)

    def _start(self, argv: list[str], env: dict[str, str], cwd: Path, stdin: BinaryIO) -> subprocess.Popen[bytes]:
        with self._lock:
            if self._closed:
                raise ValueError
            child = subprocess.Popen(  # noqa: S603 - registered binary, fixed switches, question only on stdin
                argv,
                cwd=cwd,
                env=env,
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self._running.add(child)
            OWN_FORKS.add(child.pid)
            return child

    def _run(self, argv: list[str], env: dict[str, str], cwd: Path, stdin: BinaryIO, timeout: int) -> tuple[int, bytes]:
        """Its exit code and output."""
        deadline = time.monotonic() + timeout
        child = self._start(argv, env, cwd, stdin)
        assert child.stdout
        try:
            data = bytearray()
            with selectors.DefaultSelector() as pipes:
                pipes.register(child.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not pipes.select(remaining):
                        raise TimeoutError
                    chunk = os.read(child.stdout.fileno(), 8192)
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > MAX_OUTPUT:
                        raise ValueError
            return child.wait(timeout=max(0, deadline - time.monotonic())), bytes(data)
        finally:
            try:
                if child.returncode is None:
                    _stop(child)
            finally:
                child.stdout.close()
                with self._lock:
                    self._running.discard(child)
                    OWN_FORKS.discard(child.pid)

    def _signed_out(self, spec: RuntimeConfig, home: Path, moved: bool, user_home: str) -> str:
        """On a Mac the login is in the Keychain, which the daemon may not be let read: told apart by the CLI's own
        file, which says who is signed in."""
        if sys.platform == "darwin" and spec.login_check:
            adapter = LOGIN_ADAPTERS[spec.login_check]
            root = adapter.label_root(Path(user_home), home, moved) if adapter.label_root else home
            if adapter.label(root)():
                return f"Side chat couldn't read {spec.label}'s login on this Mac."
        return f"{spec.label} isn't signed in on {self.machine}."

    def ask(
        self,
        runtime: RuntimeConfig,
        home: Path,
        parent: str | None,
        payload: str,
        *,
        home_value: str | None = None,
        model: str | None = None,
    ) -> str:
        spec = shipped_spec(runtime.name)
        if (
            not spec
            or runtime.side_fork != spec.side_fork
            or spec.side_fork not in ADAPTERS
            or runtime.account_home_env != spec.account_home_env
            or runtime.login_check != spec.login_check
            or runtime.auth_overrides != spec.auth_overrides
            or runtime.binary != spec.binary
            or not spec.account_home_env
            or not home.is_absolute()
        ):
            raise Unavailable("Side chat is not supported by this runtime.")
        adapter = ADAPTERS[spec.side_fork]
        binary = shutil.which(spec.binary, path=os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p)))
        if not binary:
            raise Unavailable("Side chat CLI is unavailable.")
        user_home = self.env.get("HOME") or str(Path.home())
        try:
            with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as stdin:
                cwd = Path(tmp)
                env = adapter.environment(
                    Place(tmp, binary, spec.account_home_env, home, home_value, user_home, self.env)
                )
                code, version = self._run([binary, *adapter.version_args], env, cwd, stdin, 5)
                if code or not adapter.accepts(version.decode(errors="replace").strip()):
                    raise Unavailable(f"Side chat requires {adapter.verified}.")
                stdin.write(payload.encode())
                stdin.seek(0)
                code, output = self._run([binary, *adapter.arguments(parent, model)], env, cwd, stdin, TIMEOUT)
                return adapter.answer(cwd, code, output)
        except NotSignedIn:
            raise Unavailable(self._signed_out(spec, home, bool(home_value), user_home)) from None
        except (TimeoutError, subprocess.TimeoutExpired):
            raise Unavailable("The side question took too long and was stopped. Nothing was retried.") from None
        except (OSError, ValueError):
            raise Unavailable("The side question did not finish. Nothing was retried.") from None
