"""The MCP tools an agent makes and keeps its own triggers with: `create_trigger` (for events from outside muxtower,
delivered to the agent itself as a task: its instruction, then the event's data; the owner may aim it elsewhere
before approving it, and teammates hand work over with send_task, never a trigger), `list_triggers` and
`change_trigger` (pause, resume, delete), each on the calling session's own triggers only, which it reaches by
its own MCP identity. With a time, `create_trigger` makes a timer for the session itself, which needs no approval
(`planning.py` has its bounds); for a teammate, a new session each time or only a push it waits for the owner's approval
like any other (`Planner.propose`). With `when_session` it goes off by what sessions do (`tool_events.py`): for itself
by sessions it names at once too, everything else waits for the owner. `change_trigger`'s `nothing_new` and `done` are
the word on a run that goes in this session, whoever made the timer. A trigger for events from outside that an agent
makes fires nothing until the owner approves it on a device (never through MCP); no secret goes to the agent (its
watcher fires it through `muxtower trigger`). On a node they are asked of the hub, which keeps the triggers
(`nodes/asked.py`)."""

import logging
from collections.abc import Callable
from datetime import date, datetime
from functools import partial
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, GetJsonSchemaHandler, model_validator
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema

from muxtower.errors import Conflict, HubOutdated, Invalid, NotFound, Unavailable
from muxtower.infra.audit import AuditLog
from muxtower.mcp.caller import CALLER
from muxtower.mcp.team_tools import Forward
from muxtower.mcp.tool import Tool
from muxtower.sessions.models import Session, SessionRole
from muxtower.teams.heads import trigger_head, trigger_label
from muxtower.teams.service import Member
from muxtower.teams.tasks import TaskService
from muxtower.triggers.aim import aimed
from muxtower.triggers.concierge_places import NEEDS_A_PLACE, checked, of_project
from muxtower.triggers.framing import preview
from muxtower.triggers.messages import clock_time, how_often, its_end, next_time
from muxtower.triggers.models import (
    MAX_INSTRUCTION,
    NAME,
    RATE_PER_HOUR,
    Action,
    Dedupe,
    DeliverAction,
    NotifyAction,
    Origin,
    StartAction,
    Trigger,
    TriggerSpec,
)
from muxtower.triggers.plan_store import Cause
from muxtower.triggers.planning import MAX_PENDING, Planner, not_itself, too_many_wait
from muxtower.triggers.plans import CLOCK, Daily, Day, EndReason, Ends, Every, Once, PausedBy, Plan, When
from muxtower.triggers.results import Results
from muxtower.triggers.session_events import SessionEvent, SessionEvents
from muxtower.triggers.store import TriggerStore
from muxtower.triggers.tool_events import EVENT_FIELDS, asked_for

logger = logging.getLogger("muxtower.triggers")

ENDED = {
    EndReason.ONCE: "it went off", EndReason.DONE: "done", EndReason.RUNS: "its number of runs",
    EndReason.DATE: "its last day is over", EndReason.ARCHIVED: "its session was archived",
}  # fmt: skip
PAUSED = {
    PausedBy.OWNER: "the owner", PausedBy.AGENT: "you", PausedBy.FAILURES: "itself, after failed runs",
    PausedBy.ARCHIVED: "itself, its session was archived", PausedBy.MODE: "itself, its permission mode is gone",
    PausedBy.ROUNDS: "itself, after 10 rounds in an hour without the owner",
    PausedBy.AWAY: "itself, after 14 days without the owner",
}  # fmt: skip
DEDUPE_FIELD = "id"  # an agent's trigger drops an event whose `id` it took within a week
TEAMMATES = "to hand work to a teammate, use send_task"


def _project(m: Member) -> str | None:
    """Its project, or None for a session in no project (its "project" is only its folder's name, which two
    unrelated sessions on two machines may share)."""
    return m.project if m.project and m.project_source != "folder" else None


def may_fire(trigger: Trigger, session_id: str, find: Callable[[str], Member]) -> bool:
    """Whether a session fires it by name with its own token (`muxtower trigger` in it): one it made or that
    delivers to it, or one of its project's (delivered to a session or a role of the project, started in it, or made
    by a session of it). A session in no project fires only those. Whether it fires at all is the trigger's
    (approved, enabled)."""
    to_it = isinstance(trigger.action, DeliverAction) and trigger.action.to == session_id
    if trigger.origin.session_id == session_id or to_it:
        return True
    try:
        mine = _project(find(session_id))
    except NotFound:
        return False
    return mine is not None and mine in _projects_of(trigger, find)


def _projects_of(trigger: Trigger, find: Callable[[str], Member]) -> set[str]:
    found: set[str | None] = set()
    action = trigger.action
    sessions = [trigger.origin.session_id]
    if isinstance(action, DeliverAction):
        _, at, project = action.to.rpartition("@")
        if at:
            found.add(project)
        else:
            sessions.append(action.to)
    elif isinstance(action, StartAction):
        found.add(action.project)
    for session_id in sessions:
        if session_id:
            try:
                found.add(_project(find(session_id)))
            except NotFound:
                pass
    return {p for p in found if p}


def _aimed(me: Member, target: Member) -> None:
    """A trigger of `me`'s may reach `target`: itself, or, in a project, a session of that project. Kept for any
    target an agent may be given again; for now its triggers deliver only to itself (the owner may change it)."""
    mine = _project(me)
    if target.session.id == me.session.id:
        return
    if mine is None:
        raise Invalid("you are in no project: a trigger of yours can deliver only to you")
    if _project(target) != mine:
        raise Invalid(f"{target.session.name} is in {_project(target) or 'no project'}, not your project {mine}")


TIMER_FIELDS = {
    "at": {"type": "string", "description": "2027-01-04T16:20, the owner's time"},
    "every": {"type": "number", "description": "minutes"},
    "daily": {"type": "object", "description": '{"time": "09:00", "days": ["mon"]}'},
    "fresh": {"type": "boolean", "description": "start you fresh before each run"},
    "until": {"type": "string", "description": "runs, last day or never; default 50 runs or 7 days"},
    "to": {"type": "string", "description": "a teammate (id or role) instead of you"},
    "new_session": {"type": "boolean", "description": "a new session each time, like yours"},
    "only_push": {"type": "boolean", "description": "only push the instruction to the owner"},
}


class DailyArg(BaseModel):
    time: str = Field(pattern=CLOCK)
    days: list[Day] = Field(default_factory=list)


class TimerArgs(BaseModel):
    """What any timer an agent sets is made of."""

    name: str = Field(pattern=NAME)
    instruction: str = Field(
        min_length=1,
        max_length=MAX_INSTRUCTION,
        description="what to do when it fires, and its goal: the owner's words",
    )
    at: datetime | None = None
    every: float | None = Field(default=None, gt=0, le=366 * 1440)
    daily: DailyArg | None = None
    until: int | date | Literal["never"] | None = None

    def timer(self) -> tuple[When, Ends | None] | None:
        """The plan it asks for, and its end (None: none named); None: a trigger for events from outside."""
        given: list[When] = []
        if self.at is not None:
            given.append(Once(at=self.at))
        if self.every is not None:
            given.append(Every(seconds=max(1, round(self.every * 60))))
        if self.daily is not None:
            given.append(Daily(time=self.daily.time, days=self.daily.days))
        if not given and self.until is None:
            return None
        if len(given) != 1:
            raise Invalid("a timer needs one of `at`, `every` and `daily`")
        if self.until is not None and self.at is not None:
            raise Invalid("a timer that goes off once ends with it: leave `until` out")
        return given[0], self.ends()

    def ends(self) -> Ends | None:
        """None: it names none."""
        if self.until is None:
            return None
        if self.until == "never":
            return Ends()
        if isinstance(self.until, date):
            return Ends(on=self.until)
        if not isinstance(self.until, int) or self.until < 1:
            raise Invalid("`until` is a number of runs (1 or more), its last day, or never")
        return Ends(runs=min(self.until, 1_000_000))


class CreateArgs(TimerArgs):
    # None where not given, never False: a node refuses anything else for an older hub (`protocol.py`).
    fresh: bool | None = None
    new_session: bool | None = None
    only_push: bool | None = None
    to: str | None = None
    when_session: list[str] | str | None = None
    on: list[SessionEvent] | None = None

    @classmethod
    def __get_pydantic_json_schema__(cls, core: CoreSchema, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        """A timer's fields in few words: every agent carries them."""
        schema = handler.resolve_ref_schema(handler(core))
        schema["properties"] |= TIMER_FIELDS | EVENT_FIELDS
        return schema

    @model_validator(mode="after")
    def one_cause(self) -> Self:
        timed = self.at is not None or self.every is not None or self.daily is not None
        if self.when_session is not None and timed:
            raise ValueError("give `when_session` or a time, not both: make two triggers")
        if self.on is not None and self.when_session is None:
            raise ValueError("`on` is for `when_session`: what those sessions do")
        return self

    @model_validator(mode="after")
    def one_place(self) -> Self:
        """Of events from outside an agent's trigger reaches the agent itself. A teammate named for one is refused, so
        its agent hands work over as it should."""
        named = [n for n in ("to", "new_session", "only_push", "fresh") if getattr(self, n)]
        if len(named) > 1:
            raise ValueError(f"give one of `{'` and `'.join(named)}`")
        causes = (self.at, self.every, self.daily, self.when_session)
        if named and all(c is None for c in causes):
            if named == ["to"]:
                raise ValueError(f"for events from outside a trigger of yours delivers only to you: {TEAMMATES}")
            raise ValueError(f"`{named[0]}` is for a timer: one of `at`, `every` and `daily`, or for `when_session`")
        return self


class ForOtherArgs(TimerArgs):
    to: str = Field(description="a session's id, or role@project")

    @classmethod
    def __get_pydantic_json_schema__(cls, core: CoreSchema, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        schema = handler.resolve_ref_schema(handler(core))
        schema["properties"] |= {k: v for k, v in TIMER_FIELDS.items() if k in ("at", "every", "daily", "until")}
        return schema

    @model_validator(mode="before")
    @classmethod
    def no_more(cls, data: Any) -> Any:
        named = [n for n in ("fresh", "new_session", "only_push") if isinstance(data, dict) and data.get(n)]
        if "new_session" in named:
            raise ValueError("a new session each time: create_trigger with `new_session`")
        if isinstance(data, dict) and any(data.get(n) is not None for n in EVENT_FIELDS):
            raise ValueError("by what sessions do: create_trigger with `when_session`, and `to` for another session")
        if named:
            raise ValueError(f"`{named[0]}` is the owner's to set, in Triggers: this timer goes to a session as it is")
        return data


# In few words: what is missing or wrong its refusal says, and the card shows where.
PLACE_FIELDS = {
    "new_session": {"type": "boolean", "description": "a new session each time, in `project` or `cwd`"},
    "project": {"type": "string"},
    "cwd": {"type": "string"},
    "machine": {"type": "string"},
    "to": {"type": "string", "description": "with `when_session`: another session (id or role@project)"},
}


class ConciergesArgs(CreateArgs):
    """The concierge's: without what it is refused, and with the place of a new session, which is never its own."""

    project: str | None = None
    cwd: str | None = None
    machine: str | None = None

    @model_validator(mode="after")
    def of_new_ones(self) -> Self:
        if not self.new_session and (named := [n for n in ("project", "cwd", "machine") if getattr(self, n)]):
            raise ValueError(f"`{named[0]}` is for `new_session`")
        return self

    @classmethod
    def __get_pydantic_json_schema__(cls, core: CoreSchema, handler: GetJsonSchemaHandler) -> JsonSchemaValue:
        schema = super().__get_pydantic_json_schema__(core, handler)
        schema.pop("description", None)  # the words above are not for it
        schema["properties"] |= PLACE_FIELDS
        return schema


class NoArgs(BaseModel):
    pass


class ChangeArgs(BaseModel):
    name: str
    action: Literal["pause", "resume", "delete", "nothing_new", "done"]


_SETS = (
    'At a time or again and again ("tomorrow at 9", "check CI every 10 minutes until it is green"): give `at`, '
    "`every` or `daily`. This timer sends you the instruction then, in this session, without approval. Use it rather "
    "than your own cron, loop, sleep or script: the owner sees it and can stop it. It ends at `until`, or once you say "
    'done (change_trigger). The same name replaces it. When something outside happens ("a mail comes"): give no time. '
    "Your own script runs `muxtower trigger NAME --data -` (JSON or text, at most 64 KB, with an id); it comes to you "
    "as a task, the instruction, then its data, once the owner has approved the trigger. Whenever another session "
    "finishes, needs the owner or fails: `when_session`, for something lasting (watch_session: for now)."
)


# (the trigger, the creating session's name): tells the owner's devices one waits for approval.
AskOwner = Callable[[Trigger, str], None]


class TriggerTools:
    def __init__(
        self, store: TriggerStore, tasks: TaskService, audit: AuditLog, ask_owner: AskOwner,
        planner: Planner, results: Results, forward: Forward | None = None,
    ) -> None:  # fmt: skip
        self.store = store
        self.planner, self.results = planner, results
        self.tasks = tasks
        self.audit = audit
        self.ask_owner = ask_owner
        self.is_concierge: Callable[[str], bool] = lambda _sid: False  # set by the app: the one there is, on the hub
        # Set by the app: Conflict for a first prompt an agent may not give a new session of that runtime.
        self.refuse_prompt: Callable[[str, str], None] = lambda _text, _runtime: None
        # Set by the app, for the concierge's new sessions: the node a machine's name means, and every session there is.
        self.machine_node: Callable[[str | None], str | None] = lambda _machine: None
        self.members: Callable[[], list[Member]] = list
        self.forward = forward  # on a node: the hub answers (it keeps the triggers)

    def tools(self) -> list[Tool]:
        found = [
            Tool("create_trigger", f"{_SETS} Both reach you; one for a teammate (`to`), `new_session`, "
                 "`only_push` or any session of a project waits for the owner's approval. "
                 f"Now, {TEAMMATES}.", CreateArgs, self.create),
            Tool("list_triggers", "Your triggers: approval, paused or on, next time, last outcome.", NoArgs,
                 self.listed),
            Tool("change_trigger", "Pause, resume or delete one of your triggers. In a timer's run, before your turn "
                 "ends: nothing_new (nothing for the owner: it stays quiet) or done (goal reached: your timer ends).",
                 ChangeArgs, self.change),
        ]  # fmt: skip
        return [Tool(t.name, t.description, t.args, self._via_hub(t.name, t.run)) for t in found]

    def _via_hub(self, name: str, here: Callable[[Any], str]) -> Callable[[Any], str]:
        def run(args: BaseModel) -> str:
            if self.forward is None:
                return here(args)
            try:
                answered = self.forward(name, args.model_dump(mode="json", exclude_none=True), CALLER.get().session_id)
            except HubOutdated:
                raise  # says itself what to do
            except Unavailable as exc:
                raise Unavailable(f"the hub keeps triggers and is unreachable now ({exc}): try again later") from exc
            return here(args) if answered is None else answered

        return run

    def _me(self) -> str:
        me = CALLER.get().session_id
        if me is None:
            raise Invalid("only a session muxtower started can keep triggers: it reaches you as yourself")
        return me

    def _is_mine(self, trigger: Trigger, me: str) -> bool:
        """What a concierge set for other sessions is any later one's too, and nobody else's."""
        return self.is_concierge(me) if trigger.origin.concierge else trigger.origin.session_id == me

    def _mine(self, name: str) -> Trigger:
        me = self._me()
        try:
            found = self.store.by_name(name)
        except NotFound:
            found = None
        if found is None or not self._is_mine(found, me):
            raise NotFound(f"you have no trigger named {name!r} (list_triggers shows yours)")
        return found

    def create(self, args: CreateArgs) -> str:
        me = self.tasks.receiver(self._me(), None)
        if (planned := self._planned(me, args)) is not None:
            cause, ends = planned
            if args.fresh and not me.session.capabilities.fresh_start:
                raise Conflict("your session cannot be started fresh from muxtower: leave `fresh` out")
            action = self._elsewhere(me, args, cause)
            if action is None and isinstance(cause, SessionEvents) and cause.project is not None:
                action = DeliverAction(to=me.session.id)  # of sessions it never named, also those that join it later
            if action is not None:
                return self._proposed(me, args, action, cause, ends)
            return self._timer(me, args, cause, ends)
        _aimed(me, me)  # to itself, always: the owner may aim it elsewhere before approving it
        waiting = [
            t for t in self.store.all() if t.origin.session_id == me.session.id and t.approval.state == "pending"
        ]  # fmt: skip
        if len(waiting) >= MAX_PENDING:
            raise Invalid(too_many_wait())
        spec = TriggerSpec(
            name=args.name, instruction=args.instruction.strip(), action=DeliverAction(to=me.session.id),
            dedupe=Dedupe(field=DEDUPE_FIELD), rate_per_hour=RATE_PER_HOUR,
        )  # fmt: skip
        trigger, _ = self.store.create(spec, Origin(kind="agent", session_id=me.session.id))  # its secret: never told
        self._ask(trigger, me)
        return (
            f"Trigger {trigger.name} made for you. It waits for the owner's approval on a device (ask them): "
            f"until then its firings are logged and dropped.\nFire it: muxtower trigger {trigger.name} --data - "
            f'(the event on stdin; an "id" field skips a repeat within 7 days; at most {RATE_PER_HOUR} an hour)'
        )

    def _planned(self, me: Member, args: CreateArgs) -> tuple[Cause, Ends | None] | None:
        """What it goes by, and its end (None: none named); None: events from outside."""
        if args.when_session is None:
            return args.timer()
        directory, teams = self.tasks.directory, self.tasks.teams
        return asked_for(args.when_session, args.on, me.session, directory, teams.members), args.ends()

    def _ask(self, trigger: Trigger, me: Member) -> None:
        self.audit.record(CALLER.get().actor, "trigger_create", trigger.id, f"{trigger.name} (agent, pending)")
        try:
            self.ask_owner(trigger, me.session.name)
        except Exception:
            logger.exception("could not ask the owner to approve trigger %s", trigger.id)

    def _elsewhere(self, me: Member, args: CreateArgs, cause: Cause) -> Action | None:
        """Where a timer goes that is not for the agent itself; None: it is. A new session is as the agent's own: its
        folder, machine, agent and project; the concierge's, where the owner named (`concierge_places.py`). What could
        not be handed over there is refused now, not at its first run. So is a role that one of the sessions it names
        has now: nothing that one does would set it off."""
        text = f"{trigger_head(args.name)}\n{args.instruction}"
        if args.only_push:
            return NotifyAction()
        if args.new_session:
            session = me.session
            self.refuse_prompt(text, session.runtime)
            if session.role is SessionRole.CONCIERGE:
                return self._named(args, session)
            return StartAction(cwd=session.folder, machine=session.node, runtime=session.runtime, project=_project(me))
        if args.to is None:
            return None
        if self.is_concierge(me.session.id):
            if args.when_session is None:
                raise Invalid("for another session: set_timer_for, when the owner asks for it")
            target, to = self._other(args.to, me.session.id)
            not_itself(DeliverAction(to=target.session.id), cause)
            self.tasks.check_run(target.session, text, trigger_label(args.name))
            return DeliverAction(to=to)
        target = self.tasks.receiver(args.to, me)
        if target.session.id == me.session.id:
            return None
        if target.session.archived_at is not None:
            raise Invalid(f"{target.session.name} is archived")
        not_itself(DeliverAction(to=target.session.id), cause)
        _aimed(me, target)
        self.tasks.check_run(target.session, text, trigger_label(args.name))
        by_id = " ".join(args.to.split()).lower() == target.session.id.lower()
        return DeliverAction(to=target.session.id if by_id else f"{target.role}@{target.project}")

    def _named(self, args: CreateArgs, own: Session) -> StartAction:
        """The concierge's new session: in the folder it was given, else in the one of the project it was given."""
        if not isinstance(args, ConciergesArgs):
            raise Invalid(NEEDS_A_PLACE)
        cwd, project, machine = ((said or "").strip() or None for said in (args.cwd, args.project, args.machine))
        if cwd is None and project is None:
            raise Invalid(NEEDS_A_PLACE)
        node = self.machine_node(machine)
        if cwd is None:
            project, node, cwd = of_project(project or "", self.members(), node, machine is not None)
        return StartAction(cwd=checked(cwd, node, own.cwd), machine=node, runtime=own.runtime, project=project)

    def for_concierge(self) -> Tool:
        """The concierge's alone (`McpTools.concierge_tools`)."""
        return Tool(
            "set_timer_for",
            "Only when the owner asks for it: a timer for another session. The instruction goes to it at `at`, or "
            "`every` or `daily` until `until`, as set by you for the owner. The same name replaces it. list_triggers "
            "and change_trigger have these too. Then tell the owner in one sentence what you set, where and until "
            "when. For yourself: create_trigger.",
            ForOtherArgs, self.set_for,
        )  # fmt: skip

    def concierges_create(self) -> Tool:
        """`create_trigger` as the concierge's list shows it (`McpTools.concierge_sees`)."""
        text = (
            f"{_SETS} Both reach you; `new_session`, `only_push`, `to` and any session of a project wait for the "
            "owner's approval. A timer for another session: set_timer_for."
        )
        return Tool("create_trigger", text, ConciergesArgs, self.create)

    def set_for(self, args: ForOtherArgs) -> str:
        me = self._me()
        if not self.is_concierge(me):
            raise NotFound("only the concierge sets timers for other sessions")
        if (timer := args.timer()) is None:
            raise Invalid("give `at`, `every` or `daily`. For events from outside: create_trigger, for yourself")
        target, to = self._other(args.to, me)
        self.tasks.check_run(target.session, f"{trigger_head(args.name)}\n{args.instruction}", trigger_label(args.name))
        now = {t.id: t.session_id for t in aimed([t for t in self.store.all() if t.origin.concierge], self.tasks)}
        made = self.planner.for_other(
            me, args.name, args.instruction, DeliverAction(to=to), *timer, target.session.id, lambda t: now.get(t.id)
        )
        self.audit.record(CALLER.get().actor, "trigger_create", made.id, f"{made.name} (concierge, for {to})")
        assert made.plan is not None
        return (
            f"Timer {made.name} set for {target.session.name} ({to}), {how_often(timer[0])}: first "
            f"{next_time(made.plan, self.planner.now())}; {its_end(made.plan)}. Tell the owner."
        )

    def _other(self, to: str, me: str) -> tuple[Member, str]:
        """The session a timer of the concierge's is for, and how it is kept: by id, or by role and project."""
        to = " ".join(to.split())
        by_id = self.tasks.directory.find(to)
        if by_id is None and "@" not in to and to.lower() != "concierge":
            raise Invalid(f"{to!r} is no session's id: give one, or role@project (list_sessions shows both)")
        target = self.tasks.receiver(to, None)
        if target.session.id == me:
            raise Invalid("that is you: create_trigger without `to` is for yourself")
        if target.session.archived_at is not None:
            raise Invalid(f"{target.session.name} is archived: give another session")
        return target, to if by_id is not None else f"{target.role}@{target.project}"

    def _proposed(self, me: Member, args: CreateArgs, action: Action, when: Cause, ends: Ends | None) -> str:
        trigger = self.planner.propose(me.session.id, args.name, args.instruction, action, when, ends, bool(args.fresh))
        self._ask(trigger, me)
        assert trigger.plan is not None
        what, action = "only a push", trigger.action
        if isinstance(action, StartAction):
            where = f" on {action.machine}" if action.machine else ""
            what = f"a new session each time in {action.cwd}{where}, permission mode {action.permission_mode}"
        elif isinstance(action, DeliverAction):
            what = "to you" if action.to == me.session.id else f"to {action.to}"
        kind, much = self._said(trigger, when)
        return (
            f"{kind} {trigger.name} proposed, {much}, {what}; {its_end(trigger.plan)}. It waits for the "
            "owner's approval on a device (ask them): nothing runs before."
        )

    def _said(self, trigger: Trigger, when: Cause) -> tuple[str, str]:
        """What an agent is told it made, and what it goes off by."""
        kind = "Trigger" if isinstance(when, SessionEvents) else "Timer"
        return kind, how_often(when, partial(self._name_of, trigger.id))

    def _timer(self, me: Member, args: CreateArgs, when: Cause, ends: Ends | None) -> str:
        trigger = self.planner.own(me.session.id, args.name, args.instruction, when, ends, bool(args.fresh))
        self.audit.record(CALLER.get().actor, "trigger_create", trigger.id, f"{trigger.name} (agent, timer)")
        assert trigger.plan is not None
        kind, much = self._said(trigger, when)
        if not isinstance(when, SessionEvents):
            known = "" if self.planner.owners_zone() else " (the owner's own zone is not known here)"
            much += f": first {next_time(trigger.plan, self.planner.now())}{known}"
        return f"{kind} {trigger.name} set, {much}; {its_end(trigger.plan)}. No approval needed. " + (
            "Before each run you start fresh, with an empty conversation, once the owner has not written to you "
            "for an hour: say in the instruction all you need to know."
            if args.fresh
            else "Each run comes to you as a message once you are idle."
        )

    def _name_of(self, trigger_id: str, session_id: str) -> str:
        """One that is gone: as it was last called."""
        session = self.tasks.directory.find(session_id)
        if session is not None:
            return session.name
        return self.store.runs.events.names(trigger_id).get(session_id, session_id)

    def _timer_line(self, t: Trigger, plan: Plan, me: str) -> str:
        if plan.ended is not None:
            state = f"ended ({ENDED[plan.ended.why]})"
        elif t.approval.state == "rejected":
            state = "rejected"
        elif t.approval.state == "pending":
            state = "waiting for approval"
        elif not t.enabled:
            state = f"paused by {PAUSED[t.paused_by]}" if t.paused_by else "paused"
        else:
            state = (
                f"on · next {next_time(plan, self.planner.now())}" if plan.next_at else "on · its last run is under way"
            )
            if plan.events is not None:  # it never has a next time
                state = "on · a run is under way" if t.run else "on"
        last, run = "no run yet", t.last_run
        if run is not None:
            at = f" {clock_time(run.ended_at, plan.zone, self.planner.now())}" if run.ended_at else ""
            last = f"Run {run.number} {(run.result or '').replace('_', ' ')}{at}"
        cause = plan.when or plan.events
        often = how_often(cause, partial(self._name_of, t.id)) if cause else "not readable here"
        whose = "" if t.origin.kind == "agent" else " · the owner's now"
        ends = "" if plan.ended or cause is None else f" · {its_end(plan)}"
        where = "a new session" if isinstance(t.action, StartAction) else "only a push"
        if isinstance(t.action, DeliverAction):
            where = t.action.to
        to = "" if where == me else f" · to {where}" if isinstance(t.action, DeliverAction) else f" · {where}"
        often = often if plan.events else f"timer, {often}"
        return f"{t.name} · {often}{to}{whose} · {state}{ends} · {last} · {preview(t.instruction or '')}"

    def listed(self, _: BaseModel) -> str:
        me = self._me()
        mine = [t for t in self.store.all() if self._is_mine(t, me)]
        if not mine:
            return "You have no triggers."
        lines = []
        for t in mine:
            if t.plan is not None:
                lines.append(self._timer_line(t, t.plan, me))
                continue
            state = {"pending": "waiting for approval", "approved": "approved", "rejected": "rejected"}
            last = f"last {t.last_outcome} {t.last_fired_at:%m-%d %H:%M}" if t.last_fired_at else "never fired"
            to = t.action.to if isinstance(t.action, DeliverAction) else t.action.kind
            lines.append(
                f"{t.name} · {state[t.approval.state]} · {'on' if t.enabled else 'paused'} · to {to} · {last}"
                f" · {preview(t.instruction or '')}"
            )
        return "\n".join(lines)

    def _word(self, args: ChangeArgs) -> str:
        """On the run that goes in this session."""
        me = self._me()
        if args.action == "nothing_new":
            run = self.results.nothing_new(me, args.name)
            return f"Noted: nothing new in Run {run.number} of {args.name}. End your turn now, without a report."
        became = self.results.done(me, args.name)
        if became == "paused":
            return f"Noted. The owner paused {args.name}: it stays paused, and only they start it again."
        if became == "ended":
            self.audit.record(CALLER.get().actor, "trigger_update", args.name, f"{args.name} done")
            return f"{args.name} has ended: it goes off no more."
        return f"Noted. {args.name} is the owner's and goes on: it does not end when it is done."

    def change(self, args: ChangeArgs) -> str:
        if args.action in ("nothing_new", "done"):
            return self._word(args)
        trigger = self._mine(args.name)
        actor = CALLER.get().actor
        if args.action == "delete":
            self.planner.delete_own(trigger.id)
            self.audit.record(actor, "trigger_delete", trigger.id, trigger.name)
            return f"Trigger {trigger.name} deleted."
        enabled = args.action == "resume"
        trigger = self.planner.switch(trigger.id, enabled)
        self.audit.record(actor, "trigger_update", trigger.id, f"{trigger.name} {args.action}d")
        plan = trigger.plan
        timed = enabled and plan is not None and plan.when is not None  # by what sessions do: no next time
        then = f", next {next_time(plan, self.planner.now())}" if timed and plan is not None else ""
        return f"Trigger {trigger.name} {'resumed' if enabled else 'paused'}{then}."
