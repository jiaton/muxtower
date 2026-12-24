"""HTTP routes for viewing, creating, running, and cancelling scheduled session follow-ups."""

from typing import Any

from fastapi import APIRouter, Request

from muxtower.auth.deps import CurrentDevice
from muxtower.errors import Invalid
from muxtower.followups.models import Followup, NewFollowupRequest, format_delay
from muxtower.followups.schedule import FollowupWork
from muxtower.followups.store import FollowupStore

router = APIRouter(prefix="/v1", tags=["followups"])


def _store(request: Request) -> FollowupStore:
    return request.app.state.followups


def _work(request: Request) -> FollowupWork:
    return request.app.state.followup_work


@router.get("/sessions/{session_id}/followups", response_model=list[Followup])
def list_session_followups(session_id: str, request: Request, _: CurrentDevice, all: bool = False) -> list[Followup]:
    return _store(request).list_for_session(session_id, include_finished=all)


@router.post("/sessions/{session_id}/followups", response_model=Followup)
def create_session_followup(
    session_id: str, body: NewFollowupRequest, request: Request, device: CurrentDevice
) -> Followup:
    session = request.app.state.directory.find(session_id)
    if session is None or session.archived_at is not None:
        raise Invalid("session not found or archived")
    item = _store(request).create(
        session_id,
        body.delay,
        body.instruction,
        repeat=body.repeat,
        max_runs=body.max_runs,
        replace_existing=body.replace_existing,
    )
    request.app.state.audit.record(
        device.name,
        "followup_create",
        session_id,
        f"{item.id} delay={format_delay(item.delay_seconds)} max_runs={item.max_runs}",
    )
    return item


@router.delete("/followups/{followup_id}", response_model=Followup)
def cancel_followup(followup_id: str, request: Request, device: CurrentDevice) -> Followup:
    item = _store(request).cancel(followup_id, reason=f"cancelled by {device.name}")
    request.app.state.audit.record(device.name, "followup_cancel", item.session_id, item.id)
    return item


@router.post("/followups/{followup_id}/run", response_model=Followup)
def run_followup_now(followup_id: str, request: Request, device: CurrentDevice) -> Followup:
    return _work(request).run_now(followup_id, actor=device.name)
