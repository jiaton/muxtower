"""Gathers what `sessions/inherit.py` decides on when a session starts another: the starter as it is listed, and what
this daemon knows of the machine the new one starts on."""

from collections.abc import Callable, Mapping, Sequence, Set
from dataclasses import replace
from typing import Any

from muxtower.errors import Conflict, ConflictCode, Forbidden, Invalid
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.inherit import Asked, Taken, There, take_over
from muxtower.sessions.launch import agent_may_ask
from muxtower.sessions.models import Session

# An account that cannot be used, found before anything is started (`Accounts.resolve` and `check`, or the hub's own
# look before it asks a node): only with one of these may a start be made again without the account it took over.
ACCOUNT_CODES = frozenset({
    ConflictCode.ACCOUNT_UNAVAILABLE, ConflictCode.AGENT_LOGIN_MISSING, ConflictCode.AGENT_LOGIN_EXPIRED,
    ConflictCode.AGENT_LOGIN_UNREADABLE,
})  # fmt: skip

Reported = Callable[[str], Sequence[Mapping[str, Any]]]  # a node's runtimes, as it told them when it linked


def starter_of(directory: SessionDirectory, session_id: str | None) -> Session | None:
    """The session that hands its settings on: None for no session, one no longer listed, and the concierge."""
    if session_id is None or session_id == directory.concierge_id:
        return None
    return directory.find(session_id)


def gather(
    directory: SessionDirectory, reported: Reported, starter_id: str | None, asked: Asked, node: str | None
) -> Taken:
    """`asked.runtime` may be a name or a binary, as a start takes it. Blocking (tmux may be asked). Never raises: what
    cannot be read costs the start only what it would have taken over, and is said."""
    try:
        return _gathered(directory, reported, starter_of(directory, starter_id), asked, node)
    except Exception as exc:  # noqa: BLE001 - a start that works without a starter works with one
        why = f"your settings could not be read ({exc}), so none was taken over"
        return replace(take_over(None, asked, _NOTHING_KNOWN, {}), notes=(why,))


_NOTHING_KNOWN = There(False, lambda _: None, lambda _: None)


def _gathered(
    directory: SessionDirectory, reported: Reported, starter: Session | None, asked: Asked, node: str | None
) -> Taken:
    local = directory.local
    if starter is None:
        return take_over(None, asked, _NOTHING_KNOWN, {})

    def said(runtime: str) -> Mapping[str, Any] | None:
        return next((r for r in reported(node or "") if r.get("name") == runtime), None)

    def lacks(runtime: str) -> str | None:
        if node is None:
            known = local.runtimes.get(runtime)
            missing = known is None or local.tmux.finds(local.config.socket, known.config.binary) is None
        elif not reported(node):
            return f"it is not known whether {node} has {runtime}"
        else:
            found = said(runtime)
            missing = found is None or found.get("available") is False
        return f"{runtime} is not there" if missing else None

    def modes(runtime: str) -> Set[str] | None:
        found = said(runtime) if node is not None else None
        return {m["id"] for m in found.get("permission_modes") or ()} or None if found else None

    if asked.runtime is not None:
        asked = Asked(runtime_name(directory, asked.runtime), asked.mode, asked.account_id, asked.resume)
    return take_over(starter, asked, There(starter.node == node, lacks, modes), local.runtimes)


def runtime_name(directory: SessionDirectory, asked: str) -> str:
    try:
        return directory.local.resolve_runtime(asked).name
    except Invalid:
        return asked  # not one known here (a node's own)


def check_asked(
    directory: SessionDirectory, runtime: str, mode: str | None, may_escalate: bool, its_own: str | None = None
) -> None:
    """Forbidden: a mode above what the owner set up and what the starter runs in (`its_own`)."""
    if not mode:
        return
    found = directory.local.resolve_runtime(runtime)
    agent_may_ask(found.config, mode, directory.local.launch_defaults(found.name)[0], may_escalate, its_own)


def may_try_without_account(
    directory: SessionDirectory, taken: Taken, mode: str | None, may_escalate: bool, refused: Conflict
) -> bool:
    """Whether a start that failed with `refused` is made once more, as one without a starter: only for an account that
    was taken over, refused before anything ran, and never in a mode asked for (`mode`) that only its starter's own
    mode allowed."""
    if taken.account_id is None or refused.response.code not in ACCOUNT_CODES:
        return False
    try:
        check_asked(directory, taken.runtime, mode, may_escalate)
    except Forbidden:
        return False
    return True
