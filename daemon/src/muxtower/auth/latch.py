"""The pairing latch: once a device was ever paired here, what the `muxtower` command asks that pairs, joins, leaves or
revokes waits for the owner's confirmation on a device (`auth/confirm.py`). Before that (a fresh install) there is
no device to confirm with, so the command acts at once, as it does on a joined computer (`auth/routes.py` `waits`).

The latch is a file in the state folder (`pairing-latch`, 0600), read when the daemon starts and never through the
API: revoking every device does not open it again. Every device lost? Stop the daemon, write the word `open` into the
file, start it, then `muxtower pair`. The start that reads the word closes the file again: for an hour, or until a code
the command made is used, the command may pair at once, and nothing else. Anyone with a shell as the owner's user can
do that, an agent too: it is no boundary against one (docs/security.md), only out of the command's and the API's reach,
and loud: it is logged, as is a start without the file though a device was paired before, and the use of the code is
told to every device paired (`auth/notices.py`)."""

import logging
import time
from collections.abc import Callable
from pathlib import Path

logger = logging.getLogger("muxtower")

LATCH_FILE = "pairing-latch"
OPEN = "open"
OPEN_SECONDS = 3600


def locked_out(path: Path) -> str:
    """What the command is told when no device can confirm (every one revoked or lost)."""
    return (
        f"no paired device can confirm this. If you lost them all: stop the daemon, run `echo {OPEN} > '{path}'`, "
        "start it again, then run `muxtower pair` (docs/security.md)"
    )


class PairingLatch:
    def __init__(self, path: Path, devices: Callable[[], int], paired_before: Callable[[], bool]) -> None:
        self.path = path
        self.clock = time.monotonic
        self._open_until: float | None = None
        try:
            word: str | None = path.read_text().strip()  # here only: what is written later counts from the next start
        except FileNotFoundError:
            word = None
        except (OSError, ValueError):
            word = ""
        self.closed = word is not None
        if word == OPEN:
            self._open()
        elif self.closed:
            return
        elif devices():  # an install from before the latch, with devices: it is closed for them
            self.close()
        elif paired_before():
            logger.warning(
                "the pairing latch %s is gone though a device was paired here before: the muxtower command pairs "
                "the next device without a confirmation. If you did not delete it, check who did: anyone with a "
                "shell as this user can.",
                path,
            )

    def _open(self) -> None:
        try:
            self._write()
        except OSError as exc:
            logger.warning("the pairing latch %s says open but stays closed: it cannot be written (%s)", self.path, exc)
            return
        self._open_until = self.clock() + OPEN_SECONDS
        logger.warning(
            "the pairing latch %s said open: for an hour, or until its code is used, `muxtower pair` pairs without a "
            "confirmation. If you did not write that, check who did: anyone with a shell as this user can.",
            self.path,
        )

    @property
    def opened(self) -> bool:
        """The command may pair at once, and nothing else, though a device was paired here."""
        return self._open_until is not None and self.clock() < self._open_until

    def end_open(self) -> bool:
        """A code the command made is used; whether that ended it."""
        was, self._open_until = self.opened, None
        return was

    def close(self) -> None:
        if not self.closed:
            self._write()
            self.closed = True

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            "A device was paired here: the muxtower command's pairing waits for a device's confirmation.\n"
            f"Every device lost? Write only the word {OPEN} here, with the daemon stopped (docs/security.md).\n"
        )
        self.path.chmod(0o600)
