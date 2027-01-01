from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from muxtower.sessions.models import Session


@dataclass
class TeamRecord:
    session_id: str
    role: str | None = None
    note: str | None = None
    project: str | None = None
    project_auto: bool = False  # worked out by muxtower (from git), not set by an agent or the owner
    agent_id: str | None = None  # the agent's own id for it (Claude Code's session id, Codex's thread id)
    project_source: str | None = None  # when worked out: git remote | git root | folder


class TeamRepository(Protocol):
    def load(self) -> dict[str, TeamRecord]: ...
    def save(self, record: TeamRecord) -> None: ...
    def rename_project(self, old: str, new: str) -> int:
        """Every session of project `old` moves to `new`; returns how many."""
        ...


@dataclass(frozen=True)
class Checkout:
    """Where a folder sits in git: what the project is called after, and the checkout it is in."""

    project: str
    source: str  # git remote | git root | folder
    root: str | None = None  # the worktree's top folder
    branch: str | None = None  # None: detached, or no repository
    repo: str | None = None  # the repository's main folder, shared by all its worktrees
    remote: str | None = None  # its origin, as `owner/repo`
    known: bool = True  # False: git did not say (in time, or not let in), so this is no more than the folder's name
    gone: bool = False  # there is no such folder


class HeldReason(StrEnum):
    """Why a held task waits."""

    PROMPT = "prompt"  # its receiver waits on the owner (a permission prompt, a question)
    INPUT_BOX = "input_box"  # its receiver's input box holds text (a draft, a message not sent)
    INPUT_BOX_SHELL = "input_box_shell"  # its receiver's input box is in shell mode (`BoxState.SHELL`)
    INPUT_DISABLED = "input_disabled"  # its receiver's input box takes no message now (`Runtime.input_disabled`)
    INPUT_BOX_NOT_KNOWN = "input_box_not_known"  # its receiver's input box is not seen (`BoxState.NOT_KNOWN`)
    ERROR = "error"  # its receiver's last turn failed (`sessions/failures.py`): until its error passes
    FRESH_START = "fresh_start"  # its receiver is starting fresh (`sessions/fresh_start.py`): after its handover


@dataclass
class Task:
    """Work one session sent another. `text` is whole while it is held; the record keeps its start."""

    id: int
    at: datetime
    from_id: str | None  # None: sent from a device, not a session
    from_label: str  # "<name> (<role>)", as the prefix says it
    to_id: str
    text: str
    status: str  # delivered | held | undeliverable
    delivered_at: datetime | None = None
    held_reason: str | None = None  # why it waits while held (`HeldReason`); None: not known, or it went
    prompt: str | None = None  # delivered: the message as typed (`prompt_digest`)
    failed: str | None = None  # its turn failed, and its sender was told: the kind (`ErrorKind`)
    typed_id: str | None = None  # undeliverable as its Enter was not taken: the message it was typed as
    failed_before: datetime | None = None  # delivered after a failed turn: that failure (`TurnError.since`)
    run_id: int | None = None  # the timer's run it carries (`triggers/run_store.py`)
    chain: list[str] | None = None  # the triggers that led to it, as it was sent (`triggers/causes.py`)


@dataclass(frozen=True)
class Release:
    """When a session whose last turn failed gets one held task all the same (`teams/releases.py`)."""

    since: datetime  # the failure it is about
    step: int = 0  # how many releases in a row found it still failing
    due_at: datetime | None = None  # None: not by time
    asked: bool = False  # the owner pressed Try again
    released_at: datetime | None = None  # the last task let through
    signed_in_at: datetime | None = None  # the change of its sign-in that was for (`TurnError.signed_in_at`)


class CauseMarks(Protocol):
    """Which triggers led to what a session does (`triggers/causes.py`). Neither ever raises."""

    def of(self, session_id: str | None) -> list[str]:
        """Those a message from this session brings along."""
        ...

    def came(self, task: "Task", session: Session | None) -> None:
        """It went in, or may have. `session`: its receiver as it was before; None: not known."""
        ...


class RunMarks(Protocol):
    """What the delivery of a task that carries a timer's run marks on it, so that its text is never typed twice
    (`triggers/last_metre.py`). The delivery's copy of a task can be old: these go by its row as it is now."""

    def typing(self, task: "Task") -> bool:
        """Just before its first key. False: it must not be typed."""
        ...

    def not_typed(self, run_id: int) -> None: ...
    def going(self, run_id: int) -> None: ...
    def back(self, task: "Task") -> bool:
        """Its session is archived or gone: it waits beside the queue again, this task of it ended."""
        ...

    def refused(self, task: "Task", why: str) -> bool:
        """It can never go into this session. False: the task is not the run's any more."""
        ...

    def landed(self, run_id: int) -> None:
        """The delivery is done with it, whatever came of it."""
        ...


class TaskRepository(Protocol):
    def end_held(self, task: Task) -> None:
        """Undeliverable, if it is still held for the same receiver."""
        ...

    def releases(self) -> dict[str, Release]:
        """By session id."""
        ...

    def save_release(self, session_id: str, release: Release | None) -> None: ...

    def since(self, at: datetime, limit: int) -> list[Task]: ...

    def add(self, task: Task) -> Task:
        """Stores it (its id given here) and drops the oldest past the latest few hundred."""
        ...

    def update(self, task: Task) -> None: ...
    def last_delivered(self) -> list[Task]:
        """The task each session got last, where its turn is not known to have failed."""
        ...

    def held(self) -> list[Task]: ...
    def undelivered_as(self, typed_id: str) -> Task | None:
        """The undeliverable task typed as that message."""
        ...

    def involving(self, session_id: str, limit: int) -> list[Task]:
        """The latest tasks it was sent or sent, newest first."""
        ...

    def latest_to(self, session_ids: list[str], each: int) -> dict[str, list[Task]]: ...
