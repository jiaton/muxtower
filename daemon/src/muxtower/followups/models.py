"""Models and delay parsing for scheduled session follow-ups."""

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, Field

from muxtower.errors import Invalid

MIN_DELAY_SECONDS = 30
MAX_DELAY_SECONDS = 7 * 24 * 3600  # 7 days
MAX_RUNS = 20
DEFAULT_REPEAT_RUNS = 6
MAX_PENDING_PER_SESSION = 5
MAX_INSTRUCTION = 4000

FollowupStatus = Literal["pending", "done", "cancelled", "failed"]

_PART = re.compile(r"(\d+)\s*([smhd])", re.IGNORECASE)
_UNIT = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_delay(raw: str | int) -> int:
    """Parse a delay like '5m', '90s', '1h30m', or integer seconds into bounded seconds."""
    if isinstance(raw, bool):
        raise Invalid("delay must be seconds or a duration like '5m'")
    if isinstance(raw, int):
        seconds = raw
    else:
        text = raw.strip()
        if not text:
            raise Invalid("delay is required (for example '5m' or 300)")
        if text.isdigit():
            seconds = int(text)
        else:
            matches = list(_PART.finditer(text))
            consumed = "".join(m.group(0) for m in matches).replace(" ", "")
            if not matches or consumed != text.replace(" ", ""):
                raise Invalid(f"invalid delay {raw!r}: use seconds or s/m/h/d like '90s', '5m', '1h30m'")
            seconds = sum(int(m.group(1)) * _UNIT[m.group(2).lower()] for m in matches)
    if seconds < MIN_DELAY_SECONDS:
        raise Invalid(f"delay must be at least {MIN_DELAY_SECONDS}s (got {seconds}s)")
    if seconds > MAX_DELAY_SECONDS:
        raise Invalid(f"delay must be at most {MAX_DELAY_SECONDS}s / 7d (got {seconds}s)")
    return seconds


def format_delay(seconds: int) -> str:
    if seconds % 86400 == 0:
        return f"{seconds // 86400}d"
    if seconds % 3600 == 0:
        return f"{seconds // 3600}h"
    if seconds % 60 == 0:
        return f"{seconds // 60}m"
    return f"{seconds}s"


class Followup(BaseModel):
    id: str
    session_id: str
    instruction: str
    delay_seconds: int
    next_run_at: datetime
    runs_done: int = 0
    max_runs: int = 1
    repeat: bool = False
    status: FollowupStatus = "pending"
    last_error: str | None = None
    last_fired_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class NewFollowupRequest(BaseModel):
    delay: str | int = Field(description="duration like '5m', '90s', '1h', or integer seconds (30s..7d)")
    instruction: str = Field(min_length=1, max_length=MAX_INSTRUCTION)
    repeat: bool = Field(default=False)
    max_runs: int | None = Field(default=None, ge=1, le=MAX_RUNS)
    replace_existing: bool = Field(default=False)
