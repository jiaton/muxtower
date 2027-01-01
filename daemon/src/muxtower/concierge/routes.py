"""POST /v1/concierge/restart: the owner starts the concierge again, with a new conversation. A device's alone: never
through MCP."""

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from muxtower.auth.deps import CurrentDevice
from muxtower.errors import Conflict

router = APIRouter(prefix="/v1", tags=["concierge"])


class RestartConcierge(BaseModel):
    session_id: str = Field(
        min_length=1,
        description="the concierge's session as the owner saw it. Another one runs by now: it was started again "
        "meanwhile, and nothing more is done",
    )


class ConciergeRestarted(BaseModel):
    session_id: str = Field(description="the concierge that runs now")


@router.post(
    "/concierge/restart",
    responses={409: {"description": "it is off, none runs, or the new one did not start: the one before runs on"}},
)
def restart_concierge(body: RestartConcierge, request: Request, _: CurrentDevice) -> ConciergeRestarted:
    """A new concierge in place of the one that runs. Once it runs, the one before is archived, its conversation kept;
    its triggers, and the sessions it watches, go on with the new one. A hub from before answers 404."""
    raise Conflict("the concierge cannot be restarted from here yet")
