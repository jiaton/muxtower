"""Which hub this daemon joined, as a node: its address, the name it got there and its token (0600).

Only a missing file means no hub. One that is there but cannot be read (no file descriptor left, say) is answered with
what was last read or saved: taken for "left the hub", a node would drop its link and forget what it kept for it."""

import json
import logging
import os
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

logger = logging.getLogger("muxtower.hub")


@dataclass(frozen=True)
class Joined:
    url: str
    name: str
    token: str


class HubStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()  # joined from a request's thread, cleared from the link's: never half of either
        self.last: Joined | None = None  # as last read or saved, without a look at the file
        self.unread = True  # the file could not be read yet: `last` says nothing
        self._failing = False

    def load(self) -> Joined | None:
        with self._lock:
            try:
                data = json.loads(self.path.read_text())
                self._known(Joined(url=str(data["url"]), name=str(data["name"]), token=str(data["token"])))
            except FileNotFoundError:
                self._known(None)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                if not self._failing:  # once, not at every look
                    said = "Cannot read which hub this node joined; join it again if this stays."
                    if not self.unread:
                        said = "Cannot read which hub this node joined, going by what was last read."
                    logger.warning("%s (%s: %s)", said, self.path, type(exc).__name__)
                self._failing = True
            return self.last

    def now(self) -> Joined | None:
        """The hub it joined, read just now: none where the file cannot be read, whatever was last read."""
        with self._lock:
            joined = self.load()
            return None if self._failing else joined

    def standalone(self) -> bool:
        """For hub-only local tools even a cached absence is insufficient when the file cannot be read."""
        with self._lock:
            return self.load() is None and not self.unread and not self._failing

    def _known(self, joined: Joined | None) -> None:
        self.last, self.unread, self._failing = joined, False, False

    def save(self, joined: Joined) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._write(json.dumps(asdict(joined)).encode())
            self._known(joined)

    def _write(self, data: bytes) -> None:
        """Whole or not at all: a disk that fills up as another hub is joined must not cost the one before. Beside the
        file first, only this user's from the moment it exists (it holds the token)."""
        part = self.path.with_name(self.path.name + ".part")
        part.unlink(missing_ok=True)  # of a daemon killed as it wrote
        try:
            fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                while data:
                    data = data[os.write(fd, data) :]
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(part, self.path)
        except BaseException:
            part.unlink(missing_ok=True)
            raise

    def clear(self) -> None:
        with self._lock:
            self.path.unlink(missing_ok=True)
            self._known(None)

    def clear_if(self, joined: Joined) -> bool:
        """Forgets that hub, unless another was joined since; whether it did."""
        with self._lock:
            if self.load() != joined:
                return False
            self.clear()
            return True
