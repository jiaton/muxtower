"""The lines an agent draws under its input box while it waits for its usage limit to reset and then goes on by itself
(`[errors.goes_on]`). Only that place counts: a reply, a file shown or a draft may hold the same words."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Annotated

from pydantic import BaseModel, Field, model_validator

from muxtower.matching import TIMED_OUT
from muxtower.runtimes.kinds import ATOMIC
from muxtower.runtimes.patterns import MULTILINE, ScreenPattern
from muxtower.runtimes.resets import reset_time, usable_formats

WHERE = "errors.goes_on"


class GoesOnConfig(BaseModel):
    pattern: str  # the lines are there
    at: str | None = None  # when it goes on: group "at" (or the first), read by `at_formats` (`resets.py`)
    at_formats: Annotated[list[str], ATOMIC] = Field(default_factory=list)

    @model_validator(mode="after")
    def _compiles(self) -> "GoesOnConfig":
        for pattern in (self.pattern, self.at):
            if pattern is not None:
                ScreenPattern(WHERE, pattern, MULTILINE)
        self.at_formats = usable_formats(self.at_formats, WHERE)
        return self


class Lines(Enum):
    THERE = "there"
    NOT_THERE = "not there"  # its input box shows, and nothing of the kind under it
    UNKNOWN = "unknown"  # no input box, or a pattern did not finish


@dataclass(frozen=True)
class GoesOnSaid:
    lines: Lines
    at: datetime | None = None  # None: they name no time, or none that is known


class GoesOn:
    def __init__(self, runtime: str, config: GoesOnConfig) -> None:
        self.pattern = ScreenPattern(f"{runtime}: {WHERE} pattern", config.pattern, MULTILINE)
        timed = config.at is not None and config.at_formats
        self.at = ScreenPattern(f"{runtime}: {WHERE} at", config.at or "", MULTILINE) if timed else None
        self.formats = config.at_formats

    def read(self, under: list[str], since: datetime) -> GoesOnSaid:
        """`under`: the lines below the input box. `since` (aware): when its turn failed. A time is placed from there,
        in this machine's local time: from now, one that still stands an hour late would be tomorrow's."""
        text = "\n".join(under)
        found = self.pattern.search(text)
        if found is TIMED_OUT:
            return GoesOnSaid(Lines.UNKNOWN)
        if found is None:
            return GoesOnSaid(Lines.NOT_THERE)
        said = self.at.search(text) if self.at is not None else None
        if said is None or said is TIMED_OUT:
            return GoesOnSaid(Lines.THERE)
        at = said.groupdict().get("at") or (said.group(1) if said.re.groups else said.group())
        return GoesOnSaid(Lines.THERE, reset_time(at or "", self.formats, since))
