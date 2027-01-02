"""A trigger set off by what sessions do: a turn finished, the owner needed, a turn failed. What the API takes and tells
of it; kept as a fourth kind of plan (`plan_store.py`)."""

from enum import StrEnum
from typing import Literal, Self

from pydantic import AwareDatetime, BaseModel, Field, model_validator

MAX_NAMED = 50  # sessions one trigger names
SHOWN_FIRST = 3  # of a list, told with the trigger itself


class SessionEvent(StrEnum):
    """What a session did that sets a trigger off."""

    FINISHED = "finished"  # a turn
    NEEDS_OWNER = "needs_owner"  # it stood like that for half a minute
    FAILED = "failed"  # a turn, and its agent does not try again by itself


# Told of a session, never asked for: one that a trigger names was archived, or is gone.
What = SessionEvent | Literal["ended"]


class SessionEvents(BaseModel):
    """Whose doing sets it off, and which. Never the session the trigger itself goes to."""

    sessions: list[str] = Field(
        default_factory=list, max_length=MAX_NAMED, description="these, by id, each once; empty: `project` says whose"
    )
    project: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
        description="any session of this project, also one that joins it later. Left out: the Concierge, hidden and "
        "archived ones, and those this trigger started",
    )
    on: list[SessionEvent] = Field(min_length=1, description="any of these, each once")

    @model_validator(mode="after")
    def whose(self) -> Self:
        """Each once, in the order given; what happens in an order of its own."""
        self.sessions = list(dict.fromkeys(self.sessions))
        self.on = [e for e in SessionEvent if e in self.on]
        if bool(self.sessions) == (self.project is not None):
            raise ValueError("name its sessions, or give their `project`: one of the two")
        return self


class NamedSession(BaseModel):
    session_id: str
    name: str = Field(description="as the list of sessions shows it, or showed it last")


class WatchedSession(NamedSession):
    gone: bool = Field(description="named one by one, and archived or not there any more: it stays in the plan")


class WatchedThere(WatchedSession):
    machine: str = Field(description="the daemon it runs on, or ran on")


class Watched(BaseModel):
    """Whose doing it goes by, without the session it goes to. Sessions named one by one: all of them, also those gone.
    Of a project: those there now."""

    count: int = Field(ge=0)
    first: list[WatchedSession] = Field(
        max_length=SHOWN_FIRST, description=f"at most {SHOWN_FIRST}; all: GET /v1/triggers/{{id}}/watched"
    )


class Told(BaseModel):
    """What set a run off."""

    count: int = Field(ge=1, description="how many sessions its message tells of, not how many events")
    what: What | None = Field(
        default=None,
        description="what they did; ended: named one by one, and archived or gone. null: not all the same",
    )
    first: list[NamedSession] = Field(
        max_length=SHOWN_FIRST, description=f"at most {SHOWN_FIRST}, by their names as they were then"
    )


class Slowed(BaseModel):
    """It ran a lot without the owner, and goes off less often until they are at it again."""

    gap: Literal[600, 3600] = Field(description="seconds between two runs, at least")
    runs: int = Field(description="how many it had without the owner")
    next_from: AwareDatetime | None = Field(
        default=None, description="no run before this; null: that time has passed, the next event sets it off"
    )
