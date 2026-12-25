"""Lists folders without ever waiting on a disk itself. A drive that hangs (a network share that is gone) holds
whoever reads it, and a thread held so can be neither stopped nor left behind: it would keep the daemon from exiting.
So each listing is a process of its own (`child.py`), one at a time, with an answer after a second at the latest: an
empty one when it took longer. That process is killed; one that even this does not end keeps its place, and until it is
gone every answer here is empty at once, with nothing started. No worker thread waits for any of it."""

import asyncio
import json
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from muxtower.infra import mac_folders

logger = logging.getLogger(__name__)

SECONDS = 1.0
# Isolated and without site-packages: it starts sooner, and imports nothing from the folder it runs in.
COMMAND = (sys.executable, "-I", "-S", "-X", "utf8", str(Path(__file__).with_name("child.py")))


def command() -> tuple[str, ...]:
    """On a Mac, with the folders macOS guards: what is in them is looked at only once the path typed is."""
    return (*COMMAND, *("/".join(name) for name in mac_folders.FOLDERS)) if mac_folders.is_mac() else COMMAND


class FolderLister:
    def __init__(self, run: Sequence[str] | None = None, seconds: float = SECONDS) -> None:
        self._command = command() if run is None else run
        self._seconds = seconds
        self._turn = asyncio.Lock()  # held until the listing's process is gone, not only until its answer
        self._overdue = False
        self._ending: set[asyncio.Task[None]] = set()

    async def list(self, typed: str) -> list[str]:
        """The folders matching `typed`, in full; empty when there are none, or none can be told in time."""
        if self._overdue:
            return []
        deadline = asyncio.get_running_loop().time() + self._seconds
        try:
            async with asyncio.timeout_at(deadline):
                await self._turn.acquire()
        except TimeoutError:
            return []
        try:
            process = await asyncio.create_subprocess_exec(
                *self._command, cwd="/", env={"HOME": os.path.expanduser("~")},
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )  # fmt: skip
        except BaseException as exc:
            self._turn.release()
            if not isinstance(exc, OSError):
                raise
            logger.warning("could not start a folder listing: %s", exc)
            return []
        try:
            async with asyncio.timeout_at(deadline):
                out, _ = await process.communicate(typed.encode(errors="replace"))
            found = json.loads(out)
        except (TimeoutError, ValueError, OSError):
            found = []
        finally:  # whoever asked may have gone too (cancelled)
            self._end(process)
        return [str(folder) for folder in found]

    def _end(self, process: asyncio.subprocess.Process) -> None:
        if process.returncode is not None:
            self._turn.release()
            return
        self._overdue = True
        try:
            process.kill()
        except ProcessLookupError:
            pass
        ending = asyncio.create_task(self._gone(process))
        self._ending.add(ending)
        ending.add_done_callback(self._ending.discard)

    async def _gone(self, process: asyncio.subprocess.Process) -> None:
        try:
            await process.wait()
        finally:
            self._overdue = False
            self._turn.release()
