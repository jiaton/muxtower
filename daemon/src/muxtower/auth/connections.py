"""The streams open now, by the token each was opened with: when that token goes, they end (`auth/service.py` `revoke`).

By the token, not its name: a new one may have the name at once (a hub's device gets a new key for a computer), and
SQLite gives a new row the id of the last one deleted, so a token is told by its id and when it was made."""

import asyncio
import contextlib
import threading
from collections import defaultdict
from datetime import datetime

from muxtower.auth.ports import DeviceToken

Key = tuple[int, datetime]


def key_of(token: DeviceToken) -> Key:
    return token.id, token.created_at


class OpenConnection:
    """One stream, made on the event loop that serves it; ended from any thread."""

    def __init__(self, token: DeviceToken) -> None:
        self.token = token
        self.ended = False  # from now on nothing may be sent to it
        self._loop = asyncio.get_running_loop()
        self._told = asyncio.Event()

    def end(self) -> None:
        self.ended = True
        with contextlib.suppress(RuntimeError):  # its loop is closed: so is the connection
            self._loop.call_soon_threadsafe(self._told.set)

    async def until_ended(self) -> None:
        await self._told.wait()


class OpenConnections:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open: defaultdict[Key, set[OpenConnection]] = defaultdict(set)

    def add(self, token: DeviceToken) -> OpenConnection:
        connection = OpenConnection(token)
        with self._lock:
            self._open[key_of(token)].add(connection)
        return connection

    def remove(self, connection: OpenConnection) -> None:
        key = key_of(connection.token)
        with self._lock:
            self._open[key].discard(connection)
            if not self._open[key]:
                del self._open[key]

    def end(self, token: DeviceToken) -> None:
        """Once the token is gone for good (its transaction committed): every stream opened with it."""
        with self._lock:
            found = list(self._open.get(key_of(token), ()))
        for connection in found:
            connection.end()

    def count(self) -> int:
        with self._lock:
            return sum(len(connections) for connections in self._open.values())
