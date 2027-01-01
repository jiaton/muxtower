"""The owner's tap that has a session resumed once its usage limit is over (`resumes.py`), and its cancel. Only for a
device: the `muxtower` command, which agents can run, is refused, and no tool of theirs leads here. Nothing is typed
while the request waits: what came of it is in `Session.continues`."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AwareDatetime, BaseModel, Field

from muxtower.auth.deps import OwnerDevice
from muxtower.auth.routes import Audit
from muxtower.errors import ConflictResponse
from muxtower.sessions.models import Continues
from muxtower.sessions.resume_rounds import ResumeRounds
from muxtower.sessions.routes import Directory

router = APIRouter(prefix="/v1", tags=["sessions"])

SINCE = "`Continues.failed_since` of the card that was tapped: 409, code `limit_changed`, once another failure stands"


def _rounds(request: Request) -> ResumeRounds:
    rounds: ResumeRounds = request.app.state.resume_rounds
    return rounds


Rounds = Annotated[ResumeRounds, Depends(_rounds)]


class ResumeAfterLimit(BaseModel):
    when: Literal["reset", "now"] = Field(
        description="reset: once its usage limit is over (the tap `at`). now: at once (the tap `now`), not before that"
    )
    failed_since: AwareDatetime = Field(description=SINCE)


CHANGED: dict[int | str, dict[str, Any]] = {
    409: {"model": ConflictResponse, "description": "`limit_changed`: that tap is not offered any more"}
}


@router.post("/sessions/{session_id}/resume-after-limit", responses=CHANGED)
def resume_after_limit(
    session_id: str, body: ResumeAfterLimit, device: OwnerDevice, rounds: Rounds, directory: Directory, audit: Audit
) -> Continues | None:
    """Have muxtower type one line there that resumes it. Asked twice: once. Answers what its card shows now."""
    rounds.ask(session_id, body.when, body.failed_since)
    audit.record(device.name, "resume_after_limit", session_id, f"when={body.when}")
    return directory.get(session_id).continues


@router.delete("/sessions/{session_id}/resume-after-limit", responses=CHANGED)
def cancel_resume_after_limit(
    session_id: str,
    failed_since: Annotated[AwareDatetime, Query(description=SINCE)],
    device: OwnerDevice,
    rounds: Rounds,
    directory: Directory,
    audit: Audit,
) -> Continues | None:
    """Nothing is typed there then. One that is not set: as it is. 409 once its line is on its way."""
    rounds.cancel(session_id, failed_since)
    audit.record(device.name, "resume_after_limit_cancel", session_id)
    return directory.get(session_id).continues
