"""What `app.py` puts together of the triggers that go by what sessions do."""

from collections.abc import Callable, Mapping

from muxtower.sessions.finished import Turns
from muxtower.triggers.engine import TimerEngine
from muxtower.triggers.event_loop import EventLoop
from muxtower.triggers.events import Finder


def event_loop(
    engine: TimerEngine, here: Callable[[], Mapping[str, bool]], goes_on: Callable[[str], bool],
    is_hub: Callable[[], bool],
) -> EventLoop:  # fmt: skip
    """`here`: each computer, with whether its link is up and its list came. `goes_on`: whether another session takes
    the place of one that is archived or gone."""
    finder = Finder(engine.store, engine.tasks, Turns(engine.tasks.directory), lambda: engine.service.now())
    finder.here, finder.goes_on = here, goes_on
    return EventLoop(finder, is_hub, engine.store.touched)
