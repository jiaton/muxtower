"""Which hub this daemon joined, as a node: its address, the name it got there and its token (0600)."""

import json
import threading
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class Joined:
    url: str
    name: str
    token: str


class HubStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.RLock()  # joined from a request's thread, cleared from the link's: never half of either

    def load(self) -> Joined | None:
        with self._lock:
            try:
                data = json.loads(self.path.read_text())
                return Joined(url=str(data["url"]), name=str(data["name"]), token=str(data["token"]))
            except (OSError, ValueError, KeyError):
                return None

    def save(self, joined: Joined) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.touch(mode=0o600)
            self.path.chmod(0o600)
            self.path.write_text(json.dumps(asdict(joined)))

    def clear(self) -> None:
        with self._lock:
            self.path.unlink(missing_ok=True)

    def clear_if(self, joined: Joined) -> bool:
        """Forgets that hub, unless another was joined since; whether it did."""
        with self._lock:
            if self.load() != joined:
                return False
            self.clear()
            return True
