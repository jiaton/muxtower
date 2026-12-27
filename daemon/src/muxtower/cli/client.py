"""How the CLI reaches the daemon on this machine: its own socket (`command/link.py`), or, for a session's script, the
local URL with the session's token."""

import contextlib
import http.client
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Protocol

from pydantic import BaseModel

from muxtower.cli.local import LocalError, local_tool
from muxtower.command import link
from muxtower.config import Settings
from muxtower.hooks.ports import MCP_TOKEN_ENV
from muxtower.infra.tmux import STARTED_INSIDE_CLAUDE

NOT_INSIDE_CLAUDE = (
    "not starting the muxtower daemon from inside Claude Code (its sandbox and provider settings would carry into "
    "every session): run `muxtower serve` or `muxtower run …` in a normal terminal"
)


def start_installed_service() -> str | None:
    """Starts the service `muxtower setup` installed (and enabled), so `run` and `pair` never start a second,
    unmanaged daemon beside it; the service manager's name, or None when there is none to start."""
    from pathlib import Path

    from muxtower.cli.setup.managed import start_installed
    from muxtower.cli.setup.system import RealSystem

    return start_installed(RealSystem(), sys.platform, os.environ, Path.home())


class DaemonError(Exception):
    """The daemon refused (`status`: its HTTP status), or could not be reached (`status` None)."""

    def __init__(
        self, message: str, status: int | None = None, timed_out: bool = False, code: str | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code  # why, for a client (`ConflictCode`)
        self.timed_out = timed_out  # sent, and no answer came in time: the daemon may have acted on it


class Daemon(Protocol):
    """What the commands use of the daemon (`LocalDaemon`; a fake one in tests)."""

    url: str
    settings: Settings

    def request(self, method: str, path: str, body: Any = None) -> Any: ...

    def running(self) -> bool: ...


def _refused(status: int, reason: str, raw: bytes) -> DaemonError:
    try:
        said = json.loads(raw or b"{}")
    except ValueError:
        said = {}  # not the daemon's JSON (a proxy's page)
    return DaemonError(str(said.get("detail", reason)), status, code=said.get("code"))


REQUEST_SECONDS = 10.0  # how long a request waits for the daemon's answer, unless it says otherwise


class LocalDaemon:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.url = settings.local_url

    def local_tool(self, name: str, arguments: BaseModel) -> str:
        try:
            return local_tool(self.settings, name, arguments, REQUEST_SECONDS)
        except LocalError as exc:
            raise DaemonError(str(exc)) from exc

    def request(
        self, method: str, path: str, body: Any = None, timeout: float = REQUEST_SECONDS, as_session: bool = False
    ) -> Any:
        """`as_session`: with the session's own token when this runs in one (`MUXTOWER_MCP_TOKEN`, an agent's
        script), at the daemon's port; as the command otherwise, over its socket."""
        data = json.dumps(body).encode() if body is not None else None
        token = os.environ.get(MCP_TOKEN_ENV) if as_session else None
        if not token:
            return self._as_command(method, path, data, timeout)
        req = urllib.request.Request(  # noqa: S310 - local daemon URL from settings
            self.url + path,
            data=data,
            method=method,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310
                raw = res.read()
        except urllib.error.HTTPError as exc:
            raise _refused(exc.code, exc.reason, exc.read()) from exc
        except OSError as exc:
            raise self._unanswered(exc, timeout) from exc
        return json.loads(raw) if raw else None

    def _as_command(self, method: str, path: str, data: bytes | None, timeout: float) -> Any:
        try:
            connection, headers = link.reach(self.settings.state_dir, self.url, timeout)
            with contextlib.closing(connection):
                connection.request(method, path, data, {"Content-Type": "application/json", **headers})
                answer = connection.getresponse()
                raw = answer.read()
        except link.NoSocket as exc:
            raise DaemonError(str(exc)) from exc
        except (OSError, http.client.HTTPException) as exc:
            raise self._unanswered(exc, timeout) from exc
        if answer.status >= 300:
            raise _refused(answer.status, answer.reason, raw)
        return json.loads(raw) if raw else None

    def _unanswered(self, exc: Exception, timeout: float) -> DaemonError:
        if isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
            return DaemonError(f"the daemon at {self.url} did not answer within {timeout:g} s", timed_out=True)
        return DaemonError(f"cannot reach the daemon at {self.url}: {exc}")

    def running(self) -> bool:
        try:
            if link.version(link.by_socket(self.settings.state_dir, 1)) is not None:
                return True
        except (OSError, link.NoSocket):
            pass
        try:
            with urllib.request.urlopen(self.url + "/v1/health", timeout=1):  # noqa: S310
                return True
        except OSError:
            return False

    def ensure_running(self, inside: bool | None = None) -> None:
        """Starts `muxtower serve` in the background when nothing answers on the local URL; never from inside a
        Claude Code session, whose sandbox and provider settings the daemon would keep (`inside`: tests)."""
        if self.running():
            return
        if STARTED_INSIDE_CLAUDE if inside is None else inside:
            raise DaemonError(NOT_INSIDE_CLAUDE)
        if manager := start_installed_service():
            for _ in range(50):
                if self.running():
                    print(f"started the muxtower service ({manager}, {self.url})", file=sys.stderr)
                    return
                time.sleep(0.2)
            raise DaemonError(f"the muxtower service ({manager}) did not answer at {self.url} within 10 s")
        log = self.settings.state_dir / "daemon.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("ab") as out:
            subprocess.Popen(  # noqa: S603 - our own interpreter and module
                [sys.executable, "-m", "muxtower", "serve"],
                stdout=out,
                stderr=out,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                env=os.environ.copy(),
            )
        for _ in range(50):
            if self.running():
                print(f"started the muxtower daemon ({self.url}, log: {log})", file=sys.stderr)
                return
            time.sleep(0.2)
        raise DaemonError(f"the daemon did not start; see {log}")
