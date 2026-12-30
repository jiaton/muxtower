"""What a session started by a session (MCP `start_session`) takes over from its starter: decided here from what is
known, without asking anything; `mcp/taking_over.py` gathers it and `mcp/session_tools.py` starts with it.

On the starter's own machine: its runtime, permission mode, account (the same runtime only) and auto-approve, each only
where the call leaves it out. On another machine only the runtime. What was taken over and cannot be used there is left
out and said (`Taken.notes`): the start is then the one an agent without a starter would make, so it never ends in a
higher mode than that one. What the call names itself is never changed."""

from collections.abc import Callable, Mapping, Set
from dataclasses import dataclass

from muxtower.runtimes.models import DEFAULT_RUNTIME
from muxtower.runtimes.spec import PermissionMode, Runtime
from muxtower.sessions.models import Session

# `account_id` in a call: the machine's Default login, not the starter's account. No account can have this id
# (`AccountConfig.reserved_id`).
DEFAULT_LOGIN = "default"


@dataclass(frozen=True)
class Asked:
    """What the call names itself; None: left out."""

    runtime: str | None = None  # by its name
    mode: str | None = None
    account_id: str | None = None
    resume: bool = False  # an agent's conversation, by its own id: it says the runtime's kind and has an account


@dataclass(frozen=True)
class There:
    """The machine it starts on, as this daemon knows it."""

    same: bool  # the starter's own
    lacks: Callable[[str], str | None]  # why that runtime is not counted on (asked only of another machine)
    modes: Callable[[str], Set[str] | None]  # the modes it says that runtime has; None: it did not say


@dataclass(frozen=True)
class Taken:
    runtime: str  # the one to start, asked for, taken over or the usual one
    mode: str | None = None  # taken over; None: none, so the asked one or the machine's default
    its_own: str | None = None  # the starter's mode, as `runtime` has it: how high a mode it may ask for
    account_id: str | None = None  # taken over
    auto_approve: bool = False  # follows its starter's switch, as that is once the session runs
    notes: tuple[str, ...] = ()  # what was not taken over although it was left out


def _mode(runtime: Runtime, mode: str | None) -> PermissionMode | None:
    """None for one this daemon's file of that runtime does not have (a newer node's, or of its own file): it has no
    place in the order here, so it neither goes over nor raises what may be asked for."""
    return next((m for m in runtime.config.permission_modes if m.id == mode), None)


def mode_in(starter: Session, runtimes: Mapping[str, Runtime], runtime: Runtime) -> str | None:
    """The mode `starter` runs in, as `runtime` has it: the same one for its own runtime; for another only the
    unrestricted one, where both have such a mode. None: none, not known, or one its agent has left."""
    its = runtimes.get(starter.runtime)
    if its is None or starter.permission_mode is None or starter.left_mode:
        return None
    if its.name == runtime.name:
        return starter.permission_mode if _mode(runtime, starter.permission_mode) else None
    return runtime.unrestricted_mode if starter.permission_mode == its.unrestricted_mode else None


def take_over(starter: Session | None, asked: Asked, there: There, runtimes: Mapping[str, Runtime]) -> Taken:
    """`starter` None: no session asks (a device, the command, a trigger), or one that hands nothing on (the
    concierge). `runtimes`: those this daemon has, by name."""
    if starter is None or (asked.runtime is None and asked.resume):
        name = asked.runtime or DEFAULT_RUNTIME
    else:
        name = asked.runtime or starter.runtime
    if starter is None:
        return Taken(name)
    if not there.same:
        if asked.runtime is None and name != DEFAULT_RUNTIME and (why := there.lacks(name)):
            return Taken(DEFAULT_RUNTIME, notes=(f"{why}, so it runs {DEFAULT_RUNTIME}",))
        return Taken(name)
    runtime = runtimes.get(name)
    if runtime is None:
        return Taken(name)  # nothing here can say what its modes or accounts mean
    its_own, notes = mode_in(starter, runtimes, runtime), []
    mode = its_own if asked.mode is None else None
    if (
        asked.mode is None
        and starter.runtime == name
        and starter.permission_mode
        and not starter.left_mode
        and not _mode(runtime, starter.permission_mode)
    ):
        notes.append(_left_out(starter.permission_mode, "this hub does not know it"))
    if mode is not None and (why := _unusable(runtime, mode, there)):
        notes.append(_left_out(mode, why))
        mode = None
    same_login = asked.account_id is None and not asked.resume and starter.runtime == name
    return Taken(name, mode, its_own, starter.account_id if same_login else None, True, tuple(notes))


def _left_out(mode: str, why: str) -> str:
    return f"your permission mode {mode} was not taken over ({why}): it runs in the default one"


def _unusable(runtime: Runtime, mode: str, there: There) -> str | None:
    found = _mode(runtime, mode)
    if found is not None and found.gone_in is not None:  # whichever version is there: asked of none here
        return f"{runtime.config.display_label} {found.gone_in} removed it"
    listed = there.modes(runtime.name)
    return "that machine does not have it" if listed is not None and mode not in listed else None
