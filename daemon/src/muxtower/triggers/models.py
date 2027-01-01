"""Triggers: an outside event (a webhook, the owner's own script through `muxtower trigger`) that reaches an
agent as data: delivered to a session as a task, a new session started for it, or a push. Kept on the hub.

v1's one source is the fire endpoint (webhook and CLI both); email, schedules, RSS and MQTT come later as
more `Source` kinds feeding the same pipeline (filter → dedupe → rate → action)."""

from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from muxtower.notify.models import MAX_PUSHED
from muxtower.runtimes.models import DEFAULT_RUNTIME
from muxtower.teams.heads import TRIGGER_NAME
from muxtower.triggers.plans import NewPlan, PausedBy, Plan, TriggerRun
from muxtower.triggers.session_events import SessionEvents, Slowed, Watched

NAME = rf"^{TRIGGER_NAME}$"
SECRET_HEADER = "X-Muxtower-Trigger-Secret"  # noqa: S105 - a header name
MAX_BODY = 64 * 1024  # what a firing may carry
MAX_CONDITIONS = 8
MAX_INSTRUCTION = 4000
RATE_PER_HOUR = 60  # a new trigger's limit, the owner's and an agent's, unless the owner sets another or none
# How long a node waits for its hub to fire one (a start action may wait on another machine); the CLI waits longer.
ANSWER_SECONDS = 60.0

Outcome = Literal[
    "delivered", "started", "notified", "filtered", "deduped", "rate_limited", "paused", "not_approved", "failed"
]
Via = Literal["webhook", "cli", "test"]
ApprovalState = Literal["pending", "approved", "rejected"]
ShownApproval = Literal["pending", "approved", "rejected", "not_needed"]  # not_needed: an agent's timer for itself
NeedsOwner = Literal["approval", "failures", "mode", "rounds", "away"]
NoSession = Literal["nobody", "several", "gone", "archived"]


class Source(BaseModel):
    """Where its events come from. v1: its own fire endpoint (a webhook, or `muxtower trigger`)."""

    kind: Literal["webhook"] = "webhook"


class Condition(BaseModel):
    """One test of the event's payload (JSON); a trigger's conditions all hold, or it is filtered out."""

    field: str = Field(min_length=1, max_length=200, description='a dotted path into the payload: "deal.price"')
    op: Literal["equals", "contains", "regex"]
    value: str = Field(max_length=500)


class Dedupe(BaseModel):
    """An event whose key was seen within `days` is dropped. The key: the payload's `field`, else the
    firing's own (`?key=`, `--key`)."""

    field: str | None = Field(default=None, max_length=200)
    days: int = Field(default=7, ge=1, le=365)


class DeliverAction(BaseModel):
    """To a session that keeps its context across events: as a team task, queued while it works."""

    kind: Literal["deliver"] = "deliver"
    to: str = Field(min_length=1, max_length=200, description='a session id, or "role@project"')


class StartAction(BaseModel):
    """A new session per event (at most 3 of a trigger's alive at once), in `triggers.start_mode` for its runtime,
    never above a launch's default unless agents may escalate (`triggers/modes.py`). `message` is the owner's
    text; {payload} and {a.b} in it are filled in as data, inside the external-data block, never spliced into
    the instructions."""

    kind: Literal["start"] = "start"
    machine: str | None = None
    cwd: str | None = None
    role: str | None = Field(default=None, max_length=200)
    project: str | None = Field(default=None, max_length=200)
    runtime: str = DEFAULT_RUNTIME
    permission_mode: str | None = Field(
        default=None,
        max_length=100,
        description="a timer's alone: the mode its sessions run in, kept when the defaults change later. null for a "
        "new timer, another runtime, or a timer that started no sessions before: what `triggers.start_mode` says then, "
        "which is written here, so that such a timer always tells its mode. null in any other change: as it is; name "
        "a mode to get another. Refused (409) for a trigger from outside: it goes by that setting each time",
    )
    message: str | None = Field(
        default=None,
        min_length=1,
        max_length=4000,
        description="of a trigger from outside, which needs it. null for a timer: its one text is its `instruction`, "
        "and its new session gets that run's message as an existing one would; given for a timer it is refused (400)",
    )


class NotifyAction(BaseModel):
    """A push to the owner's devices."""

    kind: Literal["notify"] = "notify"


Action = Annotated[DeliverAction | StartAction | NotifyAction, Field(discriminator="kind")]


class Origin(BaseModel):
    """Whose it is: the owner's (a device's), or an agent's, made through its MCP tool (`create_trigger`), with its
    session. An agent's timer becomes the owner's once they change its instruction, `when`, `ends` or target;
    not by `tell` alone, by pausing it or by Run now."""

    kind: Literal["owner", "agent"] = "owner"
    session_id: str | None = Field(
        default=None, description="the session that created it, when an agent did (also once it is the owner's)"
    )
    concierge: bool = Field(
        default=False,
        description="a timer the concierge set for another session, as the owner asked it to. Its own, for itself, is "
        "`kind` agent with this false and its `session_id` both here and as the trigger's. Said by this alone: the "
        "session that made it may be archived since. Changed by the owner, it is theirs, and this false",
    )


class Approval(BaseModel):
    """The owner's word on it, apart from `enabled`: it fires only when enabled and approved. The owner's own
    are approved as made; an agent's wait (pending) until the owner approves them on a device. Bound to what was
    approved (its name, instruction and action): changed by anyone but the owner, it is pending again. An agent's
    timer for its own session needs none (not_needed)."""

    state: ShownApproval
    by: str | None = Field(default=None, description="the device that approved or rejected it")
    at: datetime | None = None


class TriggerSpec(BaseModel):
    name: str = Field(pattern=NAME, description="lowercase letters, digits, - and _: what `muxtower trigger` takes")
    enabled: bool = Field(default=True, description="paused: its firings are still taken and logged, as paused")
    instruction: str | None = Field(
        default=None, max_length=MAX_INSTRUCTION,
        description="what to do when it fires, the owner's words: sent before the event's data (a deliver action), "
        "or before a start action's message. A timer's one text, whatever its action; where it only pushes, "
        f"that is the push, cut after {MAX_PUSHED} characters",
    )  # fmt: skip
    source: Source = Field(default_factory=Source)
    filter: list[Condition] = Field(default_factory=list, max_length=MAX_CONDITIONS)
    dedupe: Dedupe | None = None
    # The default is for a new one that leaves it out: a kept spec always names it, null (no limit) too.
    rate_per_hour: int | None = Field(
        default=RATE_PER_HOUR, ge=1, le=10_000, description="more in an hour: rate_limited; null: no limit"
    )
    action: Action


class NewTrigger(TriggerSpec):
    plan: NewPlan | None = Field(
        default=None,
        description="set: a timer, which goes off by the clock instead of by events from outside, with an instruction "
        "and without filter or dedupe. On a hub whose `Timers.level` is below 2 only into a session that exists (a "
        "deliver action)",
    )

    @model_validator(mode="after")
    def one_text(self) -> Self:
        if self.plan is None and isinstance(self.action, StartAction) and self.action.message is None:
            raise ValueError("a trigger for events from outside needs its new session's `message`")
        return self


class TriggerPatch(BaseModel):
    name: str | None = Field(default=None, pattern=NAME)
    enabled: bool | None = None
    instruction: str | None = Field(default=None, max_length=MAX_INSTRUCTION, description='"" clears it')
    filter: list[Condition] | None = Field(default=None, max_length=MAX_CONDITIONS)
    dedupe: Dedupe | None = None
    clear_dedupe: bool = False
    rate_per_hour: int | None = Field(default=None, ge=1, le=10_000)
    clear_rate: bool = False
    action: Action | None = None
    plan: NewPlan | None = Field(
        default=None,
        description="a timer's, whole (`NewPlan`). Refused (409): a plan for a trigger from outside, and for a timer "
        "a filter, dedupe, or, where `Timers.level` is below 2, an action that starts a session or only pushes",
    )


class Started(BaseModel):
    """What its new sessions run in, as the owner sees it before they approve it."""

    machine: str = Field(description="the daemon it starts on")
    folder: str | None = Field(default=None, description="null: that machine's default folder, which is not known now")
    mode: str = Field(description="the permission mode's id, or \"agent\": the agent's own settings")
    mode_label: str = Field(description="as the agent names it")
    above_default: bool = Field(description="it may do more than a session the owner starts by default")
    mode_there: bool = Field(default=True, description="false: its agent has no such mode (any more)")


class Trigger(TriggerSpec):
    id: str
    origin: Origin = Field(default_factory=Origin)
    approval: Approval
    content: str = Field(
        default="",
        description="a hash of what an approval binds to (`approve` sends it): its name, instruction and action, and "
        "of a timer that needs one also its `when`, `ends` and `fresh`",
    )
    created_at: datetime
    updated_at: datetime
    last_fired_at: datetime | None = None
    last_outcome: Outcome | None = None
    plan: Plan | None = Field(default=None, description="a timer's; null: one for events from outside")
    session_id: str | None = Field(
        default=None,
        description="the session its target means now, by the same rule as its delivery; null: none (`no_session` "
        "says why), or it starts a new one, or only pushes",
    )
    no_session: NoSession | None = Field(
        default=None,
        description="why its target means no session now: nobody has the role, several do, the session is gone, "
        "or archived",
    )
    started: Started | None = Field(
        default=None, description="of a start action; null: none, or a hub whose `Timers.level` is below 2"
    )
    needs_owner: NeedsOwner | None = Field(
        default=None,
        description="it needs the owner: it waits for approval, or paused itself, after failed runs, because the "
        "mode of its new sessions is gone, or as it ran too much without the owner (`PausedBy`)",
    )
    paused_by: PausedBy | None = Field(
        default=None, description="who paused a timer; null: it is not paused (`enabled`), or one from outside"
    )
    run: TriggerRun | None = Field(default=None, description="a timer's run that waits or goes now: at most one")
    last_run: TriggerRun | None = Field(
        default=None, description="a timer's last run that ended, skipped ones left out (its history has them)"
    )
    watched: Watched | None = Field(
        default=None, description="whose doing sets it off, whatever its state; null: a timer, or one from outside"
    )
    round_with: list[str] = Field(
        default_factory=list,
        description="the names of the triggers it goes round with, as things are now: what one does sets off the next. "
        "It stops after one round",
    )
    runs_24h: int | None = Field(
        default=None,
        description="of one with `plan.events`: its runs handed over in the last 24 hours, skipped ones not counted. "
        "Never more than 500: that many are kept",
    )
    slowed: Slowed | None = Field(default=None, description="null: at its full pace, or paused")


class TriggerCheck(BaseModel):
    """A trigger by what sessions do, not saved yet, as its form has it."""

    id: str | None = Field(default=None, description="the one that is being changed; null: a new one")
    action: Action
    events: SessionEvents


class TriggerChecked(BaseModel):
    round_with: list[str] = Field(description="the triggers it would go round with (`Trigger.round_with`)")
    itself: bool = Field(description="it goes to a session it names itself: saving it is refused")


class ApproveTrigger(BaseModel):
    content: str = Field(min_length=1, description="the trigger's `content` as the owner saw it: changed since, 409")
    events_shown: bool = Field(
        default=False,
        description="what it goes by (`plan.events`) was shown with it. Without it, one that has them is not "
        "approved (409): the page is from before and cannot show them",
    )


class TriggerCreated(BaseModel):
    trigger: Trigger
    secret: str | None = Field(
        description=f"shown once: sent as the {SECRET_HEADER} header (or /fire/<secret>); null: a timer has none"
    )


class TriggerSecret(BaseModel):
    secret: str = Field(description="the new one, shown once; the old one no longer fires it")


class Firing(BaseModel):
    id: int
    trigger_id: str
    at: datetime
    via: Via
    key: str | None = None
    outcome: Outcome
    target: str | None = Field(default=None, description="the session it went to, or was started")
    detail: str | None = None
    bytes: int


class TestFire(BaseModel):
    payload: Any = None
    key: str | None = Field(default=None, max_length=200)


class FireByName(BaseModel):
    """`muxtower trigger <name>`: the owner's own script, on this machine (a node passes it to its hub)."""

    name: str = Field(pattern=NAME)
    payload: Any = None
    key: str | None = Field(default=None, max_length=200)
