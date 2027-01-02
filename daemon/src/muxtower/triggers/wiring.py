"""What `app.py` puts together of the triggers that go by what sessions do."""

import asyncio
import logging
from collections.abc import Callable, Mapping
from typing import Any

from muxtower.mcp.caller import Caller
from muxtower.mcp.service import McpTools
from muxtower.nodes.hub import Nodes
from muxtower.sessions.finished import Turns
from muxtower.sessions.models import Session
from muxtower.triggers.around import Around
from muxtower.triggers.causes import Causes
from muxtower.triggers.engine import TimerEngine
from muxtower.triggers.event_loop import EventLoop
from muxtower.triggers.events import Finder

logger = logging.getLogger("muxtower.triggers")


def event_loop(
    engine: TimerEngine, here: Callable[[], Mapping[str, bool]], goes_on: Callable[[str], bool],
    is_hub: Callable[[], bool], name: str,
) -> EventLoop:  # fmt: skip
    """`here`: each computer, with whether its link is up and its list came. `goes_on`: whether another session takes
    the place of one that is archived or gone. `name`: this computer's."""
    finder = Finder(engine.store, engine.tasks, Turns(engine.tasks.directory), lambda: engine.service.now())
    finder.here, finder.goes_on = here, goes_on
    engine.service.around = Around(finder, name)
    engine.service.around.new = engine.service.started
    return EventLoop(finder, is_hub, engine.store.touched)


def causes(
    engine: TimerEngine, loop: EventLoop, mcp: McpTools, nodes: Nodes, publish: Callable[[str, Any], object]
) -> Causes:  # fmt: skip
    """Every way a message goes in tells it. On a joined computer only what its hub cannot see is told, to the hub."""
    directory = engine.tasks.directory
    found = Causes(engine.db, engine.store.runs, lambda sid: directory.find(sid), lambda: engine.service.now())
    found.is_hub = loop.is_hub
    loop.causes = engine.tasks.causes = found
    loop.finder.cause = found.cause
    engine.metre.found = engine.new.began = found.run
    telling: set[asyncio.Task[None]] = set()

    def typed(caller: Caller, session: Session) -> None:
        try:
            if caller.is_owner:
                found.owner(session.id, session)
            elif loop.is_hub():
                found.message(caller.session_id, session.id, session)
            elif caller.session_id is not None:
                publish("wrote_to", {"from": caller.session_id, "to": session.id})
        except Exception:
            logger.exception("who wrote to %s is not kept", session.id)

    def heard(node: str, data: Any) -> None:
        """On the event loop."""
        task = asyncio.create_task(asyncio.to_thread(found.told, node, data))
        telling.add(task)
        task.add_done_callback(telling.discard)

    mcp.wrote, nodes.wrote_to = typed, heard
    mcp.session_tools.wrote = lambda starter, session_id: found.message(starter, session_id, None)
    return found
