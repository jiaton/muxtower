"""One of many that raises, looked at again and again: said in the log once, not at every look."""

import logging
import time

SAY_AGAIN_SECONDS = 6 * 3600.0


class Faults:
    """Which have been said, by whom they are about, their kind and where they were raised: not their words, which may
    be others each time."""

    def __init__(self, logger: logging.Logger) -> None:
        self.logger = logger
        self.clock = time.monotonic
        self._said: dict[tuple[str, str, str, int], float] = {}

    def say(self, about: str, exc: Exception) -> None:
        now, at = self.clock(), exc.__traceback__
        while at is not None and at.tb_next is not None:
            at = at.tb_next
        where = (at.tb_frame.f_code.co_filename, at.tb_lineno) if at is not None else ("", 0)
        self._said = {k: t for k, t in self._said.items() if now - t < SAY_AGAIN_SECONDS}
        if (key := (about, type(exc).__name__, *where)) not in self._said:
            self._said[key] = now
            self.logger.error("%s: goes on with the others", about, exc_info=exc)
