"""The hub's side of a node's failed fresh starts (`sessions/fresh_failures.py`): a node asks it to take each one, and
asks again until it is answered. Taken once by its id, as this process remembers: after a restart in just that moment
the owner can be told twice, whoever asked for it never is (`FreshStartRepository.take_sender`)."""

import math
import threading
from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from muxtower.errors import Conflict, Invalid
from muxtower.nodes.source import SEPARATOR
from muxtower.sessions.fresh_failures import WHY_CHARS, Failed

REMEMBERED = 1000
ID_CHARS = 100
LONGEST = timedelta(days=365)


def _word(params: dict[str, Any], name: str) -> str:
    found = params.get(name)
    if not isinstance(found, str) or not 0 < len(found) <= ID_CHARS:
        raise Invalid(f"a failed fresh start needs its {name}")
    return found


def _ago(params: dict[str, Any], name: str) -> timedelta:
    found = params.get(name)
    if isinstance(found, bool) or not isinstance(found, int | float) or not math.isfinite(found):
        raise Invalid(f"a failed fresh start needs its {name}, in seconds")
    return timedelta(seconds=min(max(0.0, found), LONGEST.total_seconds()))


class FailuresTaken:
    def __init__(
        self, listed: Callable[[str, str], str | None], tell_requester: Callable[[str, Failed], None],
        publish: Callable[[str, Any], None], clock: Callable[[], datetime],
    ) -> None:  # fmt: skip
        self.listed = listed  # the id a node's session is listed under here; None: it is not
        self.tell_requester = tell_requester
        self.publish = publish
        self.clock = clock
        self._lock = threading.Lock()
        self._taken: OrderedDict[tuple[str, str], bool] = OrderedDict()  # (node, id) -> whether it is done

    def take(self, node: str, params: dict[str, Any]) -> dict[str, Any]:
        """Blocking. `node`: whose link it came over. Answered once whoever asked has their task; the owner's push
        follows over the bus."""
        key = (node, _word(params, "id"))
        session_id, why = _word(params, "session_id"), params.get("why")
        if not isinstance(why, str):
            raise Invalid("a failed fresh start needs its reason")
        now = self.clock()
        started, failed = now - _ago(params, "started_ago"), now - _ago(params, "failed_ago")
        with self._lock:
            if (done := self._taken.get(key)) is not None:
                if not done:  # sent again meanwhile: not taken yet, so not to be forgotten there
                    raise Conflict("that failed fresh start is being taken: ask again")
                return {"taken": True}
            self._taken[key] = False
        try:
            listed = self.listed(node, session_id)
            about = None if listed else f"a session on {node}"
            told = Failed(why[:WHY_CHARS], started, failed, requester_told=True, about=about)
            listed = listed or f"{node}{SEPARATOR}{session_id}"
            self.tell_requester(listed, told)
        except BaseException:
            with self._lock:
                self._taken.pop(key, None)
            raise
        with self._lock:
            self._taken[key] = True
            while len(self._taken) > REMEMBERED:
                self._taken.popitem(last=False)
        self.publish(f"fresh_start_failed:{listed}", told)
        return {"taken": True}
