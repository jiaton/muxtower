"""The daemon's end of the command's socket.

Opened before the network port, so a command that finds the port finds the socket too; what connects meanwhile waits in
its queue. It answers once uvicorn has started (`accept`), through what `lan/live.py` uses of uvicorn as well.

One daemon listens for one state folder: it holds a lock file beside the socket until it stops, and one that finds it
held tries again (`_keep`). A socket left by one that was killed is replaced, only when nobody answers on it. Where no
place will do, the daemon serves on without the command, and its log says so."""

import asyncio
import contextlib
import fcntl
import logging
import os
import socket
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

import uvicorn
from starlette.types import ASGIApp, Receive, Scope, Send

from muxtower.auth.command import COMMAND_KEY
from muxtower.command.places import Place, Unusable, places, private_folder, private_socket

logger = logging.getLogger("muxtower")

BACKLOG = 128
RETRY_SECONDS = 1.0  # looks at its own file, or whether the place is free by now
ANSWER_SECONDS = 0.1  # whether somebody listens on a socket found in our place: asked on the event loop, too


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
        self._protocol: Callable[[], asyncio.Protocol] | None = None  # once uvicorn has started
        self._keeper: asyncio.Task[None] | None = None
        self._said = ""  # why it is not open: told once, not at each try
        self._ended = False

    def open(self) -> None:
        """Listens, in the first place that will do, or says why not. Never raises; nothing after `close`."""
        if self._ended:
            return
        uid = os.geteuid()
        tried: list[str] = []
        for place in places(self.state_dir, [uid]):
            try:
                self._open(place, uid)
            except Taken as exc:  # its commands are that daemon's: a second place would split them
                tried = [str(exc)]
                break
            except (OSError, Unusable) as exc:
                tried.append(str(exc))
            else:
                if self._ended:  # closed during this very try
                    self._shut()
                    return
                if tried:
                    logger.warning("the muxtower command's socket is %s: %s", place.socket, "; ".join(tried))
                if self._said:
                    logger.info("the muxtower command reaches this daemon at %s", place.socket)
                    self._said = ""
                return
        self._say("; ".join(tried))

    def _say(self, why: str) -> None:
        if why != self._said:
            logger.error("the muxtower command cannot reach this daemon, everything else works: %s", why)
        self._said = why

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
            self._shut()
            raise

    async def accept(self, config: Any, state: Any, app_state: Any) -> None:
        """Answers from now on, and keeps the socket open until `close`. `config`, `state`, `app_state`: the running
        uvicorn server's own. Never raises."""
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
            self._protocol = protocol
            await self._answer()
        except Exception as exc:  # noqa: BLE001 - uvicorn's internals; the daemon serves on
            self.close()  # a command is refused at once, and does not wait in the queue
            self._say(f"this uvicorn ({uvicorn.__version__}) is not as expected: {exc}")
            return
        self._keeper = loop.create_task(self._keep())

    async def _answer(self) -> None:
        if self._sock is None or self._protocol is None:
            return
        loop = asyncio.get_running_loop()
        # Not serving at once: that would wait before `close` could know of the server.
        self._server = await loop.create_unix_server(self._protocol, sock=self._sock, start_serving=False)
        await self._server.start_serving()

    async def _keep(self) -> None:
        """Opens it once another daemon has let go of it, and again where its file is gone. A few file calls on the
        loop, so that `close`, on the loop too, comes before one or after it."""
        while not self._ended:
            await asyncio.sleep(RETRY_SECONDS)
            try:
                if not self._ours():
                    self._shut()
                    self.open()
                    await self._answer()
            except Exception as exc:  # noqa: BLE001 - whatever it is, the next look may find it gone
                self._shut()
                self._say(f"{type(exc).__name__}: {exc}")

    def _ours(self) -> bool:
        """Whether it is open, and its file still the one made here."""
        if self.place is None:
            return False
        try:
            found = self.place.socket.lstat()
        except OSError:
            return False
        return (found.st_dev, found.st_ino) == self._file

    def _shut(self) -> None:
        if self._ours() and self.place is not None:
            with contextlib.suppress(OSError):
                self.place.socket.unlink()
        if self._server is not None:
            self._server.close()
        if self._sock is not None:
            self._sock.close()
        if self._lock is not None:
            os.close(self._lock)
        self.place = self._file = self._server = self._sock = self._lock = None

    def close(self) -> None:
        """No new command, for good; its file goes, and the lock, so that a daemon that starts while this one still
        ends its connections gets both. Idempotent."""
        self._ended = True
        if self._keeper is not None:
            self._keeper.cancel()
            self._keeper = None
        self._shut()
