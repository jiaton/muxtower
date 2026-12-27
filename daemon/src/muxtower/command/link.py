"""The command's end of its socket: a connection to this user's daemon on this machine.

A daemon from before the socket (a package updated, its daemon not restarted yet) is still asked the way it knows: over
its port, with the token it keeps in `<state>/cli-token`. Only while no socket answers, its health names such a version
and that file is there. The file is never made here."""

import http.client
import json
import re
import socket
from pathlib import Path
from urllib.parse import urlsplit

from muxtower.command.places import Unusable, owners, places, private_folder, private_socket

FIRST_WITH_SOCKET = (0, 1, 403)
OLD_TOKEN = "cli-token"  # noqa: S105 - a file's name
HEALTH_SECONDS = 1.0


class NoSocket(Exception):
    """No daemon answers on the command's socket: where it was looked for, and why not there."""


class SocketConnection(http.client.HTTPConnection):
    """HTTP over a socket that is connected already, and over nothing else: never a port of that name."""

    auto_open = 0

    def __init__(self, connected: socket.socket, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self.sock = connected


def _connected(state_dir: Path, timeout: float) -> socket.socket:
    tried: list[str] = []
    allowed = owners(state_dir)
    for place in places(state_dir, allowed):
        sock = socket.socket(socket.AF_UNIX)
        try:
            folder = private_folder(place.folder, allowed)
            private_socket(place.socket, [folder.st_uid])
            sock.settimeout(timeout)
            sock.connect(str(place.socket))
            return sock
        except Unusable as exc:
            tried.append(str(exc))
        except (FileNotFoundError, ConnectionRefusedError, PermissionError) as exc:
            tried.append(f"{place.socket}: {exc.strerror}")
        except BaseException:
            sock.close()
            raise
        sock.close()
    raise NoSocket("; ".join(tried))


def by_socket(state_dir: Path, timeout: float) -> SocketConnection:
    """NoSocket: nobody listens; an OSError: somebody does, and does not answer."""
    return SocketConnection(_connected(state_dir, timeout), timeout)


def by_port(url: str, timeout: float) -> http.client.HTTPConnection:
    """Straight to the daemon's port: no proxy of the environment's sees what is sent."""
    at = urlsplit(url)
    return http.client.HTTPConnection(at.hostname or "127.0.0.1", at.port, timeout=timeout)


def version(connection: http.client.HTTPConnection) -> str | None:
    """What answers as a daemon's health, and closes the connection; None: nothing does."""
    try:
        connection.request("GET", "/v1/health")
        answer = connection.getresponse()
        said = json.loads(answer.read()) if answer.status == 200 else None
        return str(said.get("version") or "") if isinstance(said, dict) else None
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        connection.close()


def _before_the_socket(running: str) -> bool:
    found = re.match(r"(\d+)\.(\d+)\.(\d+)", running)
    return found is not None and tuple(map(int, found.groups())) < FIRST_WITH_SOCKET


def old_token(state_dir: Path) -> str:
    """Empty: there is none to read."""
    try:
        return (state_dir / OLD_TOKEN).read_text().strip()
    except (OSError, ValueError):
        return ""


def reach(state_dir: Path, url: str, timeout: float) -> tuple[http.client.HTTPConnection, dict[str, str]]:
    """A connection to the daemon, and the headers that say who asks. NoSocket, worded for people, when there is no
    way; an OSError when it does not answer."""
    try:
        return by_socket(state_dir, timeout), {}
    except NoSocket as exc:
        running = version(by_port(url, HEALTH_SECONDS))
        if running is None:
            raise NoSocket(f"cannot reach the daemon at {url}: {exc}") from exc
        if _before_the_socket(running) and (token := old_token(state_dir)):
            return by_port(url, timeout), {"Authorization": f"Bearer {token}"}
        raise NoSocket(
            f"the daemon at {url} runs, but its command socket does not answer here ({exc}). Run this as the user, "
            "and on the machine or in the container, that the daemon runs on. If you do, try again in a few seconds: "
            "the daemon may just have started. If that does not help, restart it"
        ) from exc
