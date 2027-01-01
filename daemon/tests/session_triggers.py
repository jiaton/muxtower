"""Triggers that go by what sessions do, for tests: put where they are kept, or made by a hub that takes them."""

from datetime import date, timedelta

from muxtower.triggers.models import Action, DeliverAction, NotifyAction, Origin, TriggerSpec
from muxtower.triggers.plan_store import PlanRow, Whose, place_of, stamp
from muxtower.triggers.plans import Ends, RunBy, RunResult, Tell, TriggerRun
from muxtower.triggers.session_events import SessionEvents
from tests.timers import Hub


def takes_events(hub: Hub) -> Hub:
    """As it will be once `Timers.level` is 3."""
    hub.service.planner.events_too = True
    return hub


def events(*sessions: str, project: str | None = None, on: tuple[str, ...] = ("finished",)) -> SessionEvents:
    return SessionEvents.model_validate({"sessions": list(sessions), "project": project, "on": list(on)})


def made(
    hub: Hub, to: str | None, cause: SessionEvents, name: str = "tell-me", whose: Whose = "owner",
    by: str | None = None, runs: int | None = None, last_day: date | None = None, approved: bool = True,
) -> str:  # fmt: skip
    """`to` None: only a push. `by`: the session whose agent made it."""
    action: Action = DeliverAction(to=to) if to else NotifyAction()
    spec = TriggerSpec(name=name, instruction="Look at what it says", action=action, rate_per_hour=None)
    ends = Ends(runs=runs, on=last_day)
    row = PlanRow(cause, "Europe/Berlin", ends, Tell.ALWAYS, whose, hub.clock, None, place=place_of(action))
    origin = Origin(kind="agent", session_id=by) if by else None
    found, _ = hub.store.create(spec, origin, approved_by=None if by else "phone", plan=row)
    if whose == "asked" and approved:
        hub.service.planner.approve(found.id, "phone", found.content, events_shown=True)
    return str(found.id)


def row_of(hub: Hub, trigger_id: str) -> PlanRow:
    row = hub.store.plans.get(trigger_id)
    assert isinstance(row, PlanRow)
    return row


def waiting(hub: Hub, trigger_id: str) -> TriggerRun:
    """A run of it that an event set off, and that waits."""
    hub.clock += timedelta(seconds=1)  # one a moment, as anywhere
    did = ("made-up-session", "finished", stamp(hub.clock), "writer", 'session_id="made-up-session" writer finished')
    hub.store.runs.events.add(trigger_id, *did)
    run = hub.store.runs.claim(trigger_id, hub.get(trigger_id).name, RunBy.EVENT, hub.clock)
    assert isinstance(run, TriggerRun)
    return run


def ran(hub: Hub, trigger_id: str, result: RunResult = RunResult.FINISHED) -> str:
    """A run from its start to its end; its message."""
    waiting(hub, trigger_id)
    hub.engine.round()
    text = hub.held()[0].text
    hub.over(trigger_id, result)
    return str(text)
