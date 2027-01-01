"""What sessions do, as the cause a trigger goes by beside the clock: a turn finished, the owner needed, a turn failed.
Kept as a fourth kind of plan (`plan_store.py`). Nothing makes one yet, and the API has no word of it."""

from enum import StrEnum
from typing import Self

from pydantic import BaseModel, Field, model_validator

MAX_NAMED = 50  # sessions one trigger names


class SessionEvent(StrEnum):
    FINISHED = "finished"  # a turn
    NEEDS_OWNER = "needs_owner"
    FAILED = "failed"  # a turn, and its agent does not try again by itself


class SessionEvents(BaseModel):
    """Whose doing it goes by, sessions by id or any of a project, and which."""

    sessions: list[str] = Field(default_factory=list, max_length=MAX_NAMED)
    project: str | None = Field(default=None, min_length=1, max_length=200)
    on: list[SessionEvent] = Field(min_length=1)

    @model_validator(mode="after")
    def whose(self) -> Self:
        """Each once: sessions in the order given, what they do in an order of its own."""
        self.sessions = list(dict.fromkeys(self.sessions))
        self.on = [e for e in SessionEvent if e in self.on]
        if bool(self.sessions) == (self.project is not None):
            raise ValueError("name its sessions, or give their `project`: one of the two")
        return self
