"""Making and changing timers: what the owner's devices and the agents' tools ask for, decided in one transaction
with the plan it is about. When one goes off is the engine's (`engine.py`)."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from muxtower.errors import Conflict, Invalid, NotFound, OwnerWrote
from muxtower.sessions.launch import AGENTS_OWN
from muxtower.sessions.models import Session
from muxtower.triggers import clock
from muxtower.triggers.fresh_runs import recent, seen
from muxtower.triggers.models import (
    Action,
    DeliverAction,
    NewTrigger,
    Origin,
    StartAction,
    Trigger,
    TriggerPatch,
    TriggerSpec,
)
from muxtower.triggers.modes import StartModes
from muxtower.triggers.plan_store import OURS, Cause, Place, PlanRow, Whose, place_of
from muxtower.triggers.plans import (
    EndReason,
    Ends,
    Every,
    Fresh,
    NewPlan,
    Once,
    PausedBy,
    RunBy,
    RunReason,
    RunState,
    Tell,
    TriggerRun,
    When,
)
from muxtower.triggers.run_store import Taken, counts, waits_again
from muxtower.triggers.session_events import SessionEvents
from muxtower.triggers.store import TriggerStore

YEARS = range(2000, 3000)  # the calendar's own edges overflow in a zone
# An agent's timers for itself, which need no approval.
OWN_ACTIVE = 10  # per session, paused ones too
# What the concierge sets for other sessions, all together and for one of them: a guard against a mistake, for the owner
# asked for each.
FOR_OTHERS, FOR_ONE = 20, 5
MAX_PENDING = 3  # an agent's triggers waiting for the owner's approval at once, per session
OWN_APART = 30  # seconds
OWN_ENDLESS = 3600  # seconds apart, or more: may go on for ever
RELOAD_TO_CHANGE = "Reload the page: it cannot show when this trigger goes off"
RELOAD_TO_APPROVE = "Reload the page to see when this trigger goes off"
NO_EVENTS = "this muxtower has no triggers that go off by what sessions do yet"
OWN_RUNS, OWN_DAYS = 50, 7  # its end, whichever comes first, where the agent names none


def following(plan: PlanRow, after: datetime) -> datetime | None:
    """Its first time after `after`; None: none comes any more, by its `when`, its last day or its number of runs. One
    that goes by what sessions do never has one, and is not over for that (`over`)."""
    assert plan.when is not None
    if isinstance(plan.when, SessionEvents):
        return None
    if plan.ends.runs is not None and plan.runs >= plan.ends.runs and not isinstance(plan.when, Once):
        return None
    last_day = None if isinstance(plan.when, Once) else plan.ends.on
    return clock.next_time(plan.when, ZoneInfo(plan.zone), plan.start, after, last_day)


def over(plan: PlanRow, now: datetime) -> EndReason | None:
    """Of one that goes by what sessions do: why it goes off no more, by its number of runs or its last day."""
    if plan.ends.runs is not None and plan.runs >= plan.ends.runs:
        return EndReason.RUNS
    past = plan.ends.on is not None and now.astimezone(ZoneInfo(plan.zone)).date() > plan.ends.on
    return EndReason.DATE if past else None


def _from_now(plan: PlanRow, now: datetime) -> PlanRow | None:
    """It is let go: with its next time; or, where sessions set it off, from now on, and nothing from before. None: it
    goes off no more."""
    if isinstance(plan.when, SessionEvents):
        return None if over(plan, now) is not None else replace(plan, start=now, next_at=None)
    later = following(plan, now)
    return None if later is None else replace(plan, next_at=later)


def _no_more(plan: PlanRow, now: datetime) -> bool:
    """Whether it goes off no more, whatever it goes by."""
    return over(plan, now) is not None if isinstance(plan.when, SessionEvents) else following(plan, now) is None


def _same(one: Cause | None, other: Cause) -> bool:
    if isinstance(one, Once) and isinstance(other, Once):
        return one.at == other.at  # the moment, however its offset is written
    return one == other


def _owners_no(timer: Trigger) -> str | None:
    """Why its agent does not start it again, nor clear it away, in words: the owner stopped it, or it paused itself
    for running so much without them, which only they lift. Rejected: on an older daemon, which asked."""
    if timer.approval.state == "rejected":
        return f"the owner rejected {timer.name}"
    if timer.paused_by is PausedBy.OWNER:
        return f"the owner paused {timer.name}"
    return f"{timer.name} ran a lot without the owner and is paused" if timer.paused_by in OURS else None


def _not_endless(when: Cause, ends: Ends) -> None:
    if isinstance(when, SessionEvents):  # however rarely its sessions do something, nobody can know beforehand
        if ends == Ends():
            raise Invalid("one that goes off by what sessions do may not go on for ever: give `until` an end")
        return
    apart = when.seconds if isinstance(when, Every) else 86400
    if apart < OWN_ENDLESS and ends == Ends():
        raise Invalid("only one that goes off once an hour or less often may go on for ever: give `until` an end")


def too_many_wait() -> str:
    return f"{MAX_PENDING} triggers are waiting for the owner's approval; wait or change_trigger delete one"


def _no_mode(action: Action | None) -> None:
    """A trigger from outside has no plan, which alone keeps a daemon from before from starting it in another mode."""
    if isinstance(action, StartAction) and action.permission_mode is not None:
        raise Conflict(
            "a trigger for events from outside starts in the mode of triggers.start_mode: it has none of its own"
        )


def _one_text(action: Action) -> None:
    """A timer's text is its instruction, whatever it does."""
    if isinstance(action, StartAction) and action.message is not None:
        raise Invalid("a timer's text is its instruction, for a new session too: leave the action's message out")


def _placed(action: Action, new: NewPlan | None) -> Place:
    """What its plan says of where it goes (`plan_store.py`)."""
    place = place_of(action)
    if place is not Place.SESSION and new is not None and new.fresh not in (None, Fresh.OFF):
        raise Invalid("only a session that exists can start fresh first: a new one is empty")
    return place


def _mode_kept(was: Action, new: Action) -> Action:
    """The owner's change of a timer names no mode: it stays as it is, and is never today's default: an app page from
    before sends the whole action without it. With another runtime, or no sessions before, there is none to keep."""
    if not (isinstance(was, StartAction) and isinstance(new, StartAction)) or new.permission_mode is not None:
        return new
    return new.model_copy(update={"permission_mode": was.permission_mode}) if new.runtime == was.runtime else new


def cause_of(new: NewPlan, events_too: bool) -> Cause:
    """What a plan goes by; refused where it says nothing of it, or both."""
    if (new.when is None) == (new.events is None):
        raise Invalid("a plan goes off by the clock or by what sessions do: give one of `when` and `events`")
    if new.events is not None:
        if not events_too:
            raise Conflict(NO_EVENTS)
        return new.events
    assert new.when is not None
    if new.hold_back is False:  # kept with a timer, a daemon from before could not read its plan
        raise Invalid("`hold_back` is for a trigger that goes off by what sessions do (`events`)")
    return new.when


def names_itself(action: Action, when: Cause) -> bool:
    """It goes, by id, to a session it names by id."""
    return isinstance(action, DeliverAction) and isinstance(when, SessionEvents) and action.to in when.sessions


def not_itself(action: Action, when: Cause) -> None:
    """Named by id on both sides, in the owner's as in an agent's: it would wait for its own end. One that comes to be
    the same later, by its role or its project, is left out as it happens (`events.py`)."""
    if names_itself(action, when):
        raise Invalid("it goes to a session it names itself: leave that one out, or send it to another")


def _plan_of(when: Cause, ends: Ends, fresh: Fresh) -> NewPlan:
    if isinstance(when, SessionEvents):
        return NewPlan(events=when, ends=ends, fresh=fresh)
    return NewPlan(when=when, ends=ends, fresh=fresh)


def _held_back(new: NewPlan, row: PlanRow) -> bool:
    """One it leaves out stays as it is. A timer always has the plain word, which is not kept."""
    return True if new.events is None else row.hold_back if new.hold_back is None else new.hold_back


def _in_range(when: Cause, ends: Ends) -> None:
    years = [when.at.year] if isinstance(when, Once) else []
    if ends.on is not None:
        years.append(ends.on.year)
    if any(y not in YEARS for y in years):
        raise Invalid(f"a date of a timer is in the years {YEARS.start} to {YEARS.stop - 1}")


class Planner:
    def __init__(self, store: TriggerStore, now: Callable[[], datetime]) -> None:
        self.store = store
        self.now = now
        self.setting: Callable[[], str] = lambda: ""  # the owner's zone as set (`inbox.timezone`); set by the app
        self.system: Callable[[], str | None] = clock.system_zone
        self.events_too = False  # whether this hub has triggers that go by what sessions do (`Timers.level` 3)
        self.modes: Callable[[], StartModes | None] = lambda: None  # what a new session's mode is, where none is named
        self.hurry: Callable[[int], None] = lambda _run_id: None  # a reminder's next try: now; set by the engine
        self.session: Callable[[str], Session | None] = lambda _to: None  # whom a delivery reaches now; set by the app

    def owners_zone(self) -> str | None:
        return clock.owners_zone(self.setting(), self.system())

    def zone_for(self, browser: str | None) -> str:
        """The zone a new plan is kept in. UTC, where this machine says only that, is the last resort."""
        zone = clock.first_known([self.owners_zone(), browser, self.system()])
        if zone is None:
            raise Invalid("which time zone? muxtower knows none of yours: set one in Settings (inbox.timezone)")
        return zone

    # --- made, changed -------------------------------------------------------------------------------

    def _planned(self, new: NewPlan, zone: str, row: PlanRow) -> PlanRow:
        """`row` with the plan `new` from now on; a `fresh` it leaves out stays as it is."""
        when = cause_of(new, self.events_too)
        _in_range(when, new.ends)
        if not isinstance(when, SessionEvents):
            when = clock.settled(when, ZoneInfo(zone))
        made = replace(row, when=when, zone=zone, ends=new.ends, tell=new.tell, start=self.now(), runs=0, ended=None,
                       failures=0, fresh=new.fresh or row.fresh, hold_back=_held_back(new, row))  # fmt: skip
        if _no_more(made, self.now()):
            raise Invalid("that time has passed" if isinstance(when, Once) else "its last day is over before it starts")
        return replace(made, next_at=following(made, self.now()))

    def create(self, spec: NewTrigger, new: NewPlan, device: str) -> Trigger:
        """The owner's new timer."""
        _one_text(spec.action)
        spec = spec.model_copy(update={"action": self._with_mode(spec.action)})
        self._fits(spec)
        when, place = cause_of(new, self.events_too), _placed(spec.action, new)
        not_itself(spec.action, when)
        row = PlanRow(when, "", new.ends, new.tell, "owner", self.now(), None, place=place)
        row = self._planned(new, self.zone_for(new.browser_zone), row)
        if not spec.enabled:
            row = replace(row, next_at=None, paused_by=PausedBy.OWNER)
        made = spec.model_copy(update={"rate_per_hour": None})
        trigger, _ = self.store.create(made, approved_by=device, plan=row)
        self.store.nets.owner(trigger.id, self.now())
        return trigger

    def from_outside(self, spec: NewTrigger, device: str) -> tuple[Trigger, str]:
        """The owner's new trigger for events from outside, and its secret."""
        _no_mode(spec.action)
        return self.store.create(spec, approved_by=device)

    def _with_mode(self, action: Action, kept: bool = False) -> Action:
        """A timer's new sessions run in a mode that is written down, never in the default of the day. `kept`: it is the
        one it had, gone or not."""
        if not isinstance(action, StartAction):
            return action
        modes = self.modes()
        if action.permission_mode is None:
            mode = modes.of(action.runtime).mode if modes is not None else AGENTS_OWN
            return action.model_copy(update={"permission_mode": mode})
        if not kept and modes is not None and not modes.has(action.runtime, action.permission_mode):
            raise Invalid(f"{action.runtime} has no permission mode {action.permission_mode}")
        return action

    @staticmethod
    def _fits(spec: TriggerSpec) -> None:
        if spec.filter or spec.dedupe is not None:
            raise Conflict("a timer takes no events: it has no filter and no dedupe")
        if not (spec.instruction or "").strip():
            raise Invalid("a timer needs its text: what to do when it goes off")

    def own(
        self, session_id: str, name: str, instruction: str, when: Cause, ends: Ends | None, fresh: bool = False
    ) -> Trigger:
        """An agent's timer for itself, or its trigger by what sessions it names do: at once and without approval,
        within its bounds. Made again under its name it is the same one with a new plan. `ends` None: it named no end.
        `fresh`: it starts fresh before each run, by quiet."""
        ends = self._agents_end(when, ends)
        _not_endless(when, ends)
        spec = TriggerSpec(
            name=name, instruction=instruction.strip(), action=DeliverAction(to=session_id), rate_per_hour=None
        )
        return self._agents(session_id, spec, when, ends, Fresh.QUIET if fresh else Fresh.OFF, "agent")

    def propose(
        self, session_id: str, name: str, instruction: str, action: Action, when: Cause, ends: Ends | None,
        fresh: bool = False,
    ) -> Trigger:  # fmt: skip
        """An agent's timer for anywhere but its own session, or its trigger by what any session of a project does:
        nothing runs until the owner has approved it. What it starts would run in the mode new timers are given, which
        is never above what the agent may start itself."""
        ends = self._agents_end(when, ends)
        if not isinstance(when, Once) and ends != Ends():
            ends = ends.model_copy(update={"when_done": True})
        spec = TriggerSpec(
            name=name, instruction=instruction.strip(), action=self._with_mode(action), rate_per_hour=None
        )  # fmt: skip
        return self._agents(session_id, spec, when, ends, Fresh.QUIET if fresh else Fresh.OFF, "asked")

    def for_other(
        self, concierge: str, name: str, instruction: str, to: DeliverAction, when: When, ends: Ends | None,
        target: str, means: Callable[[Trigger], str | None],
    ) -> Trigger:  # fmt: skip
        """A timer the concierge sets for another session, as the owner asked it to: at once, within bounds of its own.
        Under a name it or a concierge before it gave one already, that one with a new plan. `target`: the session `to`
        means now; `means`: the one a trigger is aimed at."""
        ends = self._agents_end(when, ends)
        _not_endless(when, ends)
        if not isinstance(when, Once) and ends != Ends():
            ends = ends.model_copy(update={"when_done": True})
        spec = TriggerSpec(name=name, instruction=instruction.strip(), action=to, rate_per_hour=None)
        return self._agents(concierge, spec, when, ends, Fresh.OFF, "concierge", target, means)

    @staticmethod
    def _room_for_others(mine: list[Trigger], to: str | None, means: Callable[[Trigger], str | None]) -> None:
        """Never those the owner stopped: the concierge cannot clear them away."""
        on = [t for t in mine if _owners_no(t) is None and not (t.plan and t.plan.ended)]
        there = [t for t in on if to is not None and means(t) == to]
        for found, most, where in ((there, FOR_ONE, "for that session"), (on, FOR_OTHERS, "in all")):
            if len(found) >= most:
                names = ", ".join(sorted(t.name for t in found))
                raise Invalid(f"{most} timers of yours are set {where} already: {names}. Ask the owner which one goes")

    def _agents_end(self, when: Cause, ends: Ends | None) -> Ends:
        """What an agent's timer ends with; None: it named none."""
        if isinstance(when, Every) and when.seconds < OWN_APART:
            raise Invalid(f"a timer of yours goes off every {OWN_APART} seconds at most")
        if ends is None and not isinstance(when, Once):
            today = self.now().astimezone(ZoneInfo(self.zone_for(None))).date()
            return Ends(runs=OWN_RUNS, on=today + timedelta(days=OWN_DAYS))
        return ends or Ends()

    def _agents(
        self, session_id: str, spec: TriggerSpec, when: Cause, ends: Ends, fresh: Fresh, whose: Whose,
        target: str | None = None, means: Callable[[Trigger], str | None] = lambda _: None,
    ) -> Trigger:  # fmt: skip
        """Made, or made again under its name, in one transaction with what it is allowed by."""
        zone, now, name = self.zone_for(None), self.now(), spec.name
        self._fits(spec)
        not_itself(spec.action, when)
        row = PlanRow(when, "", ends, Tell.ALWAYS, whose, now, None, place=place_of(spec.action))
        try:
            row = self._planned(_plan_of(when, ends, fresh), zone, row)
        except Invalid as exc:
            raise Invalid(f"{exc} (it is {now.astimezone(ZoneInfo(zone)):%Y-%m-%d %H:%M} in {zone})") from exc
        if whose == "asked":
            row = replace(row, next_at=None)  # worked out as it is approved
        with self.store.db.transaction():
            made = [t for t in self.store.all() if t.origin.kind == "agent" and t.origin.session_id == session_id]
            mine = [t for t in made if t.plan and not t.origin.concierge]
            if whose == "concierge":  # whichever concierge set them
                mine = [t for t in self.store.all() if t.origin.concierge]
            was = next((t for t in mine if t.name == name), None)
            if was is None:
                self._name_is_free(name, session_id)
            elif (no := _owners_no(was)) is not None:
                raise Conflict(f"{no}: it stays as it is. Use another name")
            waiting = [t for t in made if t is not was and t.approval.state == "pending"]
            if whose == "asked" and len(waiting) >= MAX_PENDING:
                raise Invalid(too_many_wait())
            # Those that needed no approval; not those the owner stopped: it cannot clear them away.
            own = [t for t in mine if t.approval.state == "not_needed" and _owners_no(t) is None]
            others = [t for t in own if t is not was and not (t.plan and t.plan.ended)]
            if whose == "agent" and len(others) >= OWN_ACTIVE:
                raise Invalid(f"you have {OWN_ACTIVE} timers already: change_trigger delete one you no longer need")
            if whose == "concierge":
                self._room_for_others([t for t in mine if t is not was], target, means)
            if was is None:
                return self.store.create(spec, Origin(kind="agent", session_id=session_id), plan=row)[0]
            if was.run is not None:
                self.store.runs.drop(was.run.id, now, RunReason.ENDED)  # the old plan's, if it is not typed yet
            self.store.runs.events.drop(was.id)
            kept = self.store.plans.get(was.id)
            return self.store.remake(was.id, spec, replace(row, tell=kept.tell) if kept else row)

    def approve(self, trigger_id: str, device: str, content: str | None, events_shown: bool = False) -> Trigger:
        """The owner's yes, to what they saw (`content`). A timer goes off from now on: one with no time left is
        refused, and waits for another. So is one that goes by what sessions do, where the page did not show that."""
        with self.store.db.transaction():
            kept = self.store.plans.get(trigger_id)
            if kept is not None and isinstance(kept.when, SessionEvents) and not events_shown:
                raise Conflict(RELOAD_TO_APPROVE)
            trigger, row = self.store.decide(trigger_id, "approved", device, content), self.store.plans.get(trigger_id)
            if row is not None and row.whose == "asked" and row.when is not None and row.ended is None:
                let_go = _from_now(row, self.now())
                if let_go is None:
                    raise Conflict(f"{trigger.name}: its time has passed. Give it a new one, then approve it")
                self.store.plans.save(trigger_id, let_go if trigger.enabled else replace(let_go, next_at=None))
            if row is not None:
                self.store.nets.owner(trigger_id, self.now())
        self.store.touched()
        return self.store.get(trigger_id)

    def _name_is_free(self, name: str, session_id: str) -> None:
        try:
            taken = self.store.by_name(name)
        except NotFound:
            return
        if taken.plan is not None and taken.origin.kind == "owner" and taken.origin.session_id == session_id:
            raise Conflict(f"the owner changed {name}, and it is theirs now: it stays as it is. Use another name")
        raise Conflict(f"a trigger is already named {name!r}")

    def switch(self, trigger_id: str, on: bool) -> Trigger:
        """The agent that made a timer pauses it, or lets it go on."""
        with self.store.db.transaction():
            trigger, row = self.store.get(trigger_id), self.store.plans.get(trigger_id)
            if row is None:
                return self.store.update(trigger_id, TriggerPatch(enabled=on), owner=False)
            if row.when is None:
                raise Conflict(f"{trigger.name} was made by a newer muxtower: it cannot be changed here")
            if row.ended is not None:
                raise Conflict(f"{trigger.name} has ended: create_trigger with the same name starts it anew")
            if on and (no := _owners_no(trigger)) is not None:
                raise Conflict(f"{no}: only they start it again")
            plan = self._switched(trigger, row, on, PausedBy.AGENT, self.now())
            self.store.update(trigger_id, TriggerPatch(enabled=on), owner=False)
            counted = self.store.plans.get(trigger_id) or plan  # a run that was not typed is not counted
            self.store.plans.save(trigger_id, replace(plan, runs=counted.runs))
            return self.store.get(trigger_id)

    def delete_own(self, trigger_id: str) -> None:
        """The agent that made it deletes it: a timer not against the owner's word on it."""
        with self.store.db.transaction():
            trigger = self.store.get(trigger_id)
            if trigger.plan is not None:
                changed = f"the owner changed {trigger.name}"
                no = changed if trigger.origin.kind == "owner" else _owners_no(trigger)
                if no is not None:
                    raise Conflict(f"{no}: only they delete it")
            self.store.delete(trigger_id)

    def change(self, trigger_id: str, patch: TriggerPatch, device: str) -> Trigger:
        """The owner's change, of any trigger. An agent's timer is the owner's from then on, unless only its name, its
        pushes or its pause changed."""
        with self.store.db.transaction():
            row = self.store.plans.get(trigger_id)
            if row is None:
                if patch.plan is not None:
                    self.store.get(trigger_id)  # 404 before 409
                    raise Conflict("this trigger is for events from outside: make a new one for a timer")
                _no_mode(patch.action)
                if isinstance(patch.action, StartAction) and patch.action.message is None:
                    raise Invalid("a trigger for events from outside needs its new session's `message`")
                return self.store.update(trigger_id, patch, owner=True)
            if (run := self.store.runs.open_of(trigger_id)) is not None and self.store.runs.give_back(run.id):
                # Not typed yet: it goes in with what the timer says now, where it aims now, if at all.
                row = self.store.plans.get(trigger_id) or row
            self._change_timer(self.store.get(trigger_id), row, patch, device)
            self.store.nets.owner(trigger_id, self.now())
            return self.store.get(trigger_id)

    def _change_timer(self, was: Trigger, row: PlanRow, patch: TriggerPatch, device: str) -> Trigger:
        now = self.now()
        patch = patch.model_copy(update={"rate_per_hour": None, "clear_rate": False})
        if patch.filter or patch.dedupe is not None:
            raise Conflict("a timer takes no events: it has no filter and no dedupe")
        if patch.action is not None:
            _one_text(patch.action)
            action = _mode_kept(was.action, patch.action)
            patch = patch.model_copy(update={"action": self._with_mode(action, kept=action is not patch.action)})
        elif isinstance(was.action, StartAction) and was.action.permission_mode is None:  # an older daemon set it
            action = was.action.model_copy(update={"message": None})
            patch = patch.model_copy(update={"action": self._with_mode(action)})
        plan, owned = row, False
        if patch.plan is not None:
            if patch.plan.hold_back is False and patch.plan.events is not None and was.origin.session_id is not None:
                raise Conflict(f"{was.name} was made by an agent: it always holds back when it runs a lot without you")
            plan, owned = self._replanned(row, patch.plan, was.enabled)
            if (row.ended is not None or row.when is None) and patch.enabled is None:
                patch = patch.model_copy(update={"enabled": True})  # it starts anew
            if plan.start != row.start and was.run is not None and counts(was.run):
                self.store.runs.drop(was.run.id, now, RunReason.ENDED)  # the old plan's, if it still waits
            if plan.start != row.start:
                self.store.runs.events.drop(was.id)
        elif patch.enabled and row.ended is not None:
            raise Conflict(f"{was.name} has ended: give it a new time to start it again")
        elif patch.enabled and row.when is None:
            raise Conflict(f"{was.name} was made by a newer muxtower: give it a new time, or update muxtower")
        changed = self.store.update(was.id, patch, owner=True)
        self._fits(changed)
        if plan.when is not None:
            place = _placed(changed.action, patch.plan)
            if patch.plan is not None or patch.action is not None:
                not_itself(changed.action, plan.when)
            plan = replace(plan, place=place, fresh=plan.fresh if place is Place.SESSION else Fresh.OFF)
        on = bool(patch.enabled) if patch.enabled is not None else was.enabled
        if plan.when is not None and plan.ended is None:
            plan = self._switched(was, plan, on, PausedBy.OWNER, now)
        if changed.content != was.content and (changed.instruction, changed.action) != (was.instruction, was.action):
            owned = True
        # One that waits for the owner's word still does, as it is now: to change it is not to approve it.
        waits = row.whose == "asked" and was.approval.state != "approved"
        if owned and was.origin.kind == "agent" and plan.when is not None and not waits:
            self.store.take_over(was.id, device)
            plan = replace(plan, whose="owner")
        if plan != row:
            self.store.plans.save(was.id, plan)
        return self.store.get(was.id)

    def _replanned(self, row: PlanRow, new: NewPlan, on: bool) -> tuple[PlanRow, bool]:
        """The plan after the owner sent `new`, and whether it does something else now: its `when`, its ends or its
        fresh start are others than before."""
        if isinstance(row.when, SessionEvents) and "events" not in new.model_fields_set:
            raise Conflict(RELOAD_TO_CHANGE)  # the time it sends was made up by its form
        when = cause_of(new, self.events_too)
        _in_range(when, new.ends)
        zone = clock.known_zone(row.zone) or self.zone_for(new.browser_zone)
        same = _same(row.when, when if isinstance(when, SessionEvents) else clock.settled(when, ZoneInfo(zone)))
        if not same or row.ended is not None:
            plan = self._planned(new, zone, row)
            return plan, not same or (new.ends, plan.fresh) != (row.ends, row.fresh)
        plan = replace(row, ends=new.ends, tell=new.tell, fresh=new.fresh or row.fresh, hold_back=_held_back(new, row))
        if new.ends != row.ends and not isinstance(plan.when, Once):
            now = self.now()
            later = following(plan, now)
            if on and _no_more(plan, now):
                raise Invalid("it would end at once: that day is over, or it ran that often already")
            # A time that has come and is not acted on yet stays.
            due = row.next_at is not None and row.next_at <= now
            plan = replace(plan, next_at=row.next_at if due else later if on else None)
        return plan, (new.ends, plan.fresh) != (row.ends, row.fresh)

    # --- paused, run now -----------------------------------------------------------------------------

    def _switched(self, was: Trigger, plan: PlanRow, on: bool, by: PausedBy, now: datetime) -> PlanRow:
        """Paused: nothing runs, a run that waits neither. On again: from now on, what was missed is not run."""
        if not on and not was.enabled and plan.paused_by in OURS:
            return plan  # changed while it is paused by itself: what waits for Go on waits on
        if not on:
            if was.run is not None:
                self.store.runs.drop(was.run.id, now, RunReason.PAUSED)
            self.store.runs.events.drop(was.id)
            return replace(
                plan, next_at=None, paused_by=by if was.enabled or plan.paused_by is None else plan.paused_by
            )
        if was.enabled and plan.paused_by is None:
            return plan
        again = replace(plan, paused_by=None, failures=0)
        if plan.next_at is not None:
            return again
        let_go = _from_now(again, now)
        if let_go is not None and isinstance(plan.when, SessionEvents) and plan.paused_by in OURS:
            # It listened all along: what its sessions were at as the owner tapped is not from before.
            return replace(let_go, start=plan.start)
        if let_go is None:
            raise Conflict(f"{was.name}: its time passed while it was paused. Give it a new one")
        return let_go

    def full_pace(self, trigger_id: str) -> Trigger:
        """The owner takes the slowing off."""
        trigger = self.store.get(trigger_id)
        if not trigger.enabled:
            raise Conflict(f"{trigger.name} is paused")
        if trigger.slowed is None:
            return trigger
        self.store.nets.owner(trigger_id, self.now())
        self.store.touched()
        return self.store.get(trigger_id)

    def run_now(self, trigger_id: str, shown: datetime | None = None) -> TriggerRun:
        """The owner's Run now: waits for its session as any run does. Its plan stays as it is. Where it would clear
        a session they wrote in within the hour, it asks first (`OwnerWrote`): `shown`, the time they were told of.
        Confirmed, a run of it that waits for the quiet goes now. So does a reminder that no device took yet."""
        action = self.store.get(trigger_id).action
        session = self.session(action.to) if isinstance(action, DeliverAction) else None  # before the transaction
        with self.store.db.transaction():
            trigger, plan = self.store.get(trigger_id), self.store.plans.get(trigger_id)
            if plan is None:
                raise Conflict("this trigger is not a timer: it has no Run now")
            if plan.ended is not None:
                raise Conflict(f"{trigger.name} has ended")
            if not trigger.enabled:
                raise Conflict(f"{trigger.name} is paused")
            if trigger.approval.state not in ("approved", "not_needed"):
                raise Conflict(f"{trigger.name} is not approved")
            if trigger.action != action:
                raise Conflict(f"{trigger.name} changed just now: look at it again")
            # Only for the quiet, and not marked yet: once its hour is over and it is, that round has it.
            again = trigger.run is not None and waits_again(trigger.run)
            waits = again or (
                trigger.run is not None
                and trigger.run.reason is RunReason.NOT_QUIET
                and self.store.runs.clear_of(trigger.run.id)[0] is None
            )
            if trigger.run is not None and not waits:
                raise Conflict(f"a run of {trigger.name} waits or goes already")
            at = recent(session, self.now()) if session is not None else None
            clears = plan.fresh is Fresh.QUIET and session is not None and session.capabilities.fresh_start
            if clears and session is not None and at is not None and not seen(session, at, shown):
                what = "you wrote to" if session.owner_wrote_at else "something happened in"
                raise OwnerWrote(
                    f"{what} {session.name} within the last hour, and {trigger.name} starts it fresh: nothing was "
                    "done. Confirm it in the app, or wait until it is quiet",
                    session.id, at, session.owner_wrote_at is None,
                )  # fmt: skip
            if trigger.run is not None:
                run: TriggerRun | Taken = trigger.run
            else:
                to = session.id if session is not None else None
                run = self.store.runs.claim(trigger_id, trigger.name, RunBy.NOW, self.now(), session_id=to)
            if clears and at is not None and isinstance(run, TriggerRun):
                self.store.runs.set(run.id, [RunState.WAITING], seen_wrote_at=at)
            if isinstance(run, Taken):
                raise Conflict(f"a run of {trigger.name} waits or goes already")
            self.store.nets.owner(trigger_id, self.now())
        if again:
            self.hurry(run.id)
        self.store.touched()
        return run
