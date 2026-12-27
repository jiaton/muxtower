"""The daemon's end of the command's socket.

Opened before the network port, so a command that finds the port finds the socket too; what connects meanwhile waits in
its queue. It answers once uvicorn has started (`accept`), through what `lan/live.py` uses of uvicorn as well.

One daemon listens for one state folder: it holds a lock file beside the socket while it runs. A socket left by one that
was killed is replaced, only when nobody answers on it. Where no place will do, the daemon serves on without the
command, and its log says so."""

import asyncio
import fcntl
import logging
import os
import socket
import stat
from pathlib import Path
from typing import Any

import uvicorn
from starlette.types import ASGIApp, Receive, Scope, Send

from muxtower.auth.command import COMMAND_KEY
from muxtower.command.places import Place, Unusable, places, private_folder, private_socket

logger = logging.getLogger("muxtower")

BACKLOG = 128
ANSWER_SECONDS = 1.0  # for a socket found in our place: whether somebody listens on it


class Taken(Exception):
    """Another daemon listens for this state folder."""


class CommandOnly:
    """An HTTP request that came in on the socket without a credential is the command's; one with a credential is judged
    by it, as anywhere. A WebSocket never is the command's: it uses none."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not any(name.lower() == b"authorization" for name, _ in scope["headers"]):
            scope = {**scope, COMMAND_KEY: True}
        await self.app(scope, receive, send)


def _folder(path: Path, uid: int) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        found = path.lstat()
        if stat.S_ISDIR(found.st_mode) and found.st_uid == uid and found.st_mode & 0o077:
            path.chmod(0o700)
    private_folder(path, [uid])  # read again: some file systems take a mode and keep another


def _lock(path: Path) -> int:
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        os.close(fd)
        raise Taken(f"another daemon holds {path}") from exc
    except OSError:
        os.close(fd)
        raise
    return fd


def _clear(path: Path, uid: int) -> None:
    """Removes a socket of ours that nobody listens on. Anything else in its place stays."""
    if not os.path.lexists(path):
        return
    found = path.lstat()
    if not stat.S_ISSOCK(found.st_mode) or found.st_uid != uid:
        raise Unusable(f"{path} is in the way, and not a socket of this user's")
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(ANSWER_SECONDS)
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            path.unlink()
        except OSError as exc:
            raise Taken(f"{path} is busy: {exc}") from exc
        else:
            raise Taken(f"another daemon answers on {path}")


class CommandSocket:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.place: Place | None = None  # where it listens
        self._sock: socket.socket | None = None
        self._server: asyncio.Server | None = None
        self._lock: int | None = None
        self._file: tuple[int, int] | None = None  # the socket's own file: never another's in its place

    def open(self) -> None:
        """Listens, in the first place that will do. Never raises."""
        uid = os.geteuid()
        tried: list[str] = []
        for place in places(self.state_dir, [uid]):
            try:
                self._open(place, uid)
                if tried:
                    logger.warning("the muxtower command's socket is %s: %s", place.socket, "; ".join(tried))
                return
            except Taken as exc:  # its commands are that daemon's: a second place would split them
                tried = [str(exc)]
                break
            except (OSError, Unusable) as exc:
                tried.append(str(exc))
        self._say("; ".join(tried))

    def _say(self, why: str) -> None:
        logger.error("the muxtower command cannot reach this daemon, everything else works: %s", why)

    def _open(self, place: Place, uid: int) -> None:
        _folder(place.folder, uid)
        self._lock = _lock(place.lock)
        try:
            _clear(place.socket, uid)
            self._sock = socket.socket(socket.AF_UNIX)
            self._sock.bind(str(place.socket))
            found = place.socket.lstat()
            self.place, self._file = place, (found.st_dev, found.st_ino)
            place.socket.chmod(0o600)  # until then its folder keeps others out
            private_socket(place.socket, [uid])
            self._sock.listen(BACKLOG)
            self._sock.setblocking(False)
        except BaseException:
            self.close()
            raise

    async def accept(self, config: Any, state: Any, app_state: Any) -> None:
        """Answers from now on. `config`, `state`, `app_state`: the running uvicorn server's own. Never raises."""
        if self._sock is None:
            return
        try:
            own: Any = uvicorn.Config(
                CommandOnly(config.loaded_app), proxy_headers=False, lifespan="off", log_config=None,
                access_log=config.access_log,
            )  # fmt: skip
            own.load()
            loop = asyncio.get_running_loop()

            def protocol() -> asyncio.Protocol:
                made: asyncio.Protocol = own.http_protocol_class(
                    config=own, server_state=state, app_state=app_state, _loop=loop
                )
                return made

            protocol()  # a uvicorn that makes them another way says so here, not at the first command
            self._server = await loop.create_unix_server(protocol, sock=self._sock)
        except Exception as exc:  # noqa: BLE001 - uvicorn's internals; the daemon serves on
            self.close()  # a command is refused at once, and does not wait in the queue
            self._say(f"this uvicorn ({uvicorn.__version__}) is not as expected: {exc}")

    def stop(self) -> None:
        """No new command; its file goes, if it is still the one made here. The lock stays until `close`."""
        if self._server is not None:
            self._server.close()
            self._server = None
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        if self.place is not None and self._file is not None:
            try:
                found = self.place.socket.lstat()
                if (found.st_dev, found.st_ino) == self._file:
                    self.place.socket.unlink()
            except OSError:
                pass
        self.place = self._file = None

    def close(self) -> None:
        """Idempotent."""
        self.stop()
        if self._lock is not None:
            os.close(self._lock)
            self._lock = None
