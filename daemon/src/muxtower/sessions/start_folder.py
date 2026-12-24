"""The folder a new session starts in, and creating one that is missing (`CreateSession.create_cwd`).

A missing folder is never created unasked: the start is refused with `directory_missing`, the app shows the whole
path and asks, and only its Create sends `create_cwd`. Only a path given in full (`/…`, `~/…`) is created, any number of
levels deep, and only under this machine's home or its default folder for new sessions, links followed: elsewhere the
refusal is the plain one, with nothing to ask. A folder made here is never deleted again, not even when the agent then
fails to start."""

import logging
import os

from muxtower.errors import Conflict, ConflictCode, Invalid

log = logging.getLogger(__name__)


class StartFolder:
    """Checked as it is made: `path` is there, or may be created and was allowed to be. `create` then makes it, last
    before the agent starts, so a start refused for another reason leaves no folder behind."""

    def __init__(self, asked: str | None, default: str, *, create: bool = False) -> None:
        self._raw = os.path.expanduser(asked or default)
        self._default = default
        self.path = os.path.abspath(self._raw)
        if os.path.isdir(self.path):
            return
        self._check()
        if not create:
            raise Conflict(f"the folder {self.path} does not exist", code=ConflictCode.DIRECTORY_MISSING)

    def create(self) -> None:
        if os.path.isdir(self.path):
            return
        self._check()  # again: a link may have come in the way since
        try:
            os.makedirs(self.path, exist_ok=True)
        except OSError as exc:
            raise Conflict(f"could not create the folder {self.path}: {exc.strerror or exc}") from exc
        log.info("created the folder %s for a new session", self.path)

    def _check(self) -> None:
        """Invalid: why the missing folder cannot be created here."""
        if "\0" in self._raw or not os.path.isabs(self._raw) or not self._allowed():
            raise Invalid(f"not a directory: {self.path}")
        there = self.path
        while not os.path.lexists(there):
            there = os.path.dirname(there)
        if not os.path.isdir(there):  # a file, or a link to nothing
            raise Invalid(f"not a directory: {there}")
        if not os.access(there, os.W_OK | os.X_OK):
            raise Invalid(f"the folder {self.path} does not exist, and muxtower may not create it in {there}")

    def _allowed(self) -> bool:
        real = os.path.realpath(self.path)
        roots = (os.path.realpath(os.path.expanduser(root)) for root in ("~", self._default))
        return any(os.path.commonpath((real, root)) == root for root in roots)
