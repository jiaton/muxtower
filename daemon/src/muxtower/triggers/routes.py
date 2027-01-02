"""Triggers (`models.py`): kept and edited by the owner's devices; fired by their secret (a webhook) or by
the owner's own scripts through `muxtower trigger` (a device's token, this machine's CLI). Kept on the hub: on
a node, the list and `muxtower trigger` are asked of it (`answer`, through `nodes/asked.py`)."""

import asyncio
import json
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request

from muxtower.auth.deps import CurrentDevice, get_token_service, require_device
from muxtower.auth.routes import Audit
from muxtower.auth.service import TokenService
from muxtower.errors import Conflict, ConflictResponse, Invalid, NotFound
from muxtower.infra.audit import AuditLog
from muxtower.mcp.caller import parse_session_token
from muxtower.nodes.protocol import EVENTS_SINCE, PLACES_SINCE, TIMERS_SINCE
from muxtower.nodes.source import SEPARATOR
from muxtower.teams.service import TeamService
from muxtower.teams.tasks import TaskService
from muxtower.triggers.aim import aimed
from muxtower.triggers.models import (
    ANSWER_SECONDS,
    MAX_BODY,
    SECRET_HEADER,
    ApproveTrigger,
    FireByName,
    Firing,
    NewTrigger,
    StartAction,
    TestFire,
    Trigger,
    TriggerCheck,
    TriggerChecked,
    TriggerCreated,
    TriggerPatch,
    TriggerSecret,
)  # fmt: skip
from muxtower.triggers.modes import StartMode
from muxtower.triggers.plan_store import OURS
from muxtower.triggers.planning import NO_EVENTS
from muxtower.triggers.plans import MAX_RUNS_PAGE, NEW_REASONS, SHOWN_RUNS, PausedBy, RunBy, RunNow, Timers, TriggerRun
from muxtower.triggers.service import TriggerService
from muxtower.triggers.session_events import WatchedThere
from muxtower.triggers.store import NO_MESSAGE, TriggerStore
from muxtower.triggers.tools import may_fire

router = APIRouter(prefix="/v1", tags=["triggers"])


def _store(request: Request) -> TriggerStore:
    store: TriggerStore = request.app.state.triggers
    return store


def _service(request: Request) -> TriggerService:
    service: TriggerService = request.app.state.trigger_service
    return service


def _shown(request: Request, trigger: Trigger) -> Trigger:
    """As the API tells it: with the session it is aimed at."""
    return _told([trigger], _service(request), request.app.state.team_tasks, whole=False)[0]


def _told(triggers: list[Trigger], service: TriggerService, tasks: TaskService, whole: bool = True) -> list[Trigger]:
    """Each with the session it is aimed at; one that goes by what sessions do also with whose, and its circle. `whole`:
    these are all there are."""
    if service.around is None or not any(t.plan is not None and t.plan.events for t in triggers):
        return aimed(triggers, tasks, service.started)
    return service.around.told(triggers, whole)


# On the hub, a node's request takes this long at most: a start may wait on another machine.
HUB_ASK_SECONDS = ANSWER_SECONDS


def _hubs(request: Request, params: dict[str, Any]) -> Any:
    """The hub's answer when this daemon is a node; None when it keeps the triggers itself."""
    return request.app.state.hub.ask("triggers", params, HUB_ASK_SECONDS)


def _size(payload: Any) -> int:
    """Its size in bytes, at most what an event may carry."""
    size = len(json.dumps(payload).encode())
    if size > MAX_BODY:
        raise Invalid(f"an event carries at most {MAX_BODY // 1024} KB")
    return size


def _fire_by_name(store: TriggerStore, service: TriggerService, body: FireByName) -> tuple[Trigger, Firing]:
    trigger = store.by_name(body.name)
    size = _size(body.payload)
    return trigger, service.fire(trigger, body.payload, body.key, "cli", size)


def answer(
    store: TriggerStore, service: TriggerService, audit: AuditLog, params: dict[str, Any], node: str,
    teams: TeamService | None = None, tasks: TaskService | None = None, version: int = PLACES_SINCE,
) -> Any:  # fmt: skip
    """A node's request (`nodes/asked.py`), as JSON: its list, or `muxtower trigger` run there. `version`:
    the protocol its link speaks."""
    op = params.get("op")
    if op == "list":
        kept = store.all()
        if version < TIMERS_SINCE:  # it reads no `not_needed`, and its whole list would fail on one
            kept = [t for t in kept if t.plan is None]
        found = kept if tasks is None else _told(kept, service, tasks)
        return [_to_node(t, node, version).model_dump(mode="json") for t in found]
    if op == "timers":
        return service.timers().model_dump(mode="json")
    if op == "runs":
        limit, before = params.get("limit"), params.get("before")
        size = min(limit, MAX_RUNS_PAGE) if isinstance(limit, int) and limit > 0 else SHOWN_RUNS
        runs = service.runs_in(
            f"{node}{SEPARATOR}{params.get('session')}", size, before if isinstance(before, int) else None
        )
        return [_run_to_node(r, node, version).model_dump(mode="json") for r in runs]
    if op == "start_modes":
        return [m.model_dump(mode="json") for m in _modes(service)]
    if op == "fire":
        body = FireByName.model_validate(params.get("body"))
        session = params.get("session")
        here = f"{node}{SEPARATOR}{session}" if isinstance(session, str) and session else None
        _fires(store.by_name(body.name), here, teams)
        trigger, firing = _fire_by_name(store, service, body)
        who = f"{node}: session {here}" if here else f"{node}: cli"
        audit.record(who, "trigger_fire", trigger.id, f"cli {firing.outcome}")
        return firing.model_dump(mode="json")
    raise Invalid(f"unknown triggers request {op}")


def _readable(run: TriggerRun, version: int) -> TriggerRun:
    """Without a word a node of that protocol does not know: it would fail on the whole answer."""
    new: dict[str, object] = {}
    if version < PLACES_SINCE and run.reason in NEW_REASONS:
        new["reason"] = None
    if version < EVENTS_SINCE and run.by is RunBy.EVENT:
        new["by"] = RunBy.PLAN
    return run.model_copy(update=new) if new else run


def _own(session_id: str, node: str) -> str:
    """A session by the id that node knows it by, where it is one of its own."""
    return session_id.removeprefix(f"{node}{SEPARATOR}")


def _run_to_node(run: TriggerRun, node: str, version: int) -> TriggerRun:
    new: dict[str, object] = {"session_id": _own(run.session_id, node) if run.session_id else None}
    if run.told is not None:
        first = [s.model_copy(update={"session_id": _own(s.session_id, node)}) for s in run.told.first]
        new["told"] = run.told.model_copy(update={"first": first})
    return _readable(run, version).model_copy(update=new)


def _to_node(trigger: Trigger, node: str, version: int) -> Trigger:
    """Its sessions (the one it is aimed at, those it goes by, its runs') that are the node's own by the ids the node
    knows them by."""
    runs = {"run": trigger.run, "last_run": trigger.last_run}
    told: dict[str, object] = {name: _run_to_node(run, node, version) for name, run in runs.items() if run}
    told["session_id"] = _own(trigger.session_id, node) if trigger.session_id else None
    if trigger.plan is not None and (events := trigger.plan.events) is not None:
        named = events.model_copy(update={"sessions": [_own(s, node) for s in events.sessions]})
        told["plan"] = trigger.plan.model_copy(update={"events": named})
    if trigger.watched is not None:
        first = [w.model_copy(update={"session_id": _own(w.session_id, node)}) for w in trigger.watched.first]
        told["watched"] = trigger.watched.model_copy(update={"first": first})
    if version < EVENTS_SINCE and trigger.paused_by in OURS:
        told["paused_by"] = told["needs_owner"] = None
    if version < PLACES_SINCE:
        if trigger.paused_by is PausedBy.MODE:
            told["paused_by"] = None
        if trigger.needs_owner == "mode":
            told["needs_owner"] = None
        if isinstance(trigger.action, StartAction) and trigger.action.message is None:
            told["action"] = trigger.action.model_copy(update={"message": NO_MESSAGE})
    return trigger.model_copy(update=told)


def _modes(service: TriggerService) -> list[StartMode]:
    return service.modes.all() if service.modes else []


@router.get("/triggers/start-modes")
def start_modes(request: Request, _: CurrentDevice) -> list[StartMode]:
    """The permission mode a start action's session runs in, per runtime (`triggers.start_mode`, held to the
    launch default unless agents may escalate); on a node: its hub's, where triggers fire."""
    answered = _hubs(request, {"op": "start_modes"})
    if answered is not None:
        return [StartMode.model_validate(m) for m in answered]
    return _modes(_service(request))


@router.get("/triggers/timers")
def timers(request: Request, _: CurrentDevice) -> Timers:
    """Whether there are timers here, and the zone a new one's times are in (on a node: its hub's). A hub from
    before timers answers 404: to it, `timers` is no trigger's id."""
    try:
        answered = _hubs(request, {"op": "timers"})
    except Invalid:  # a hub from before them knows no such request
        return Timers(available=False)
    return _service(request).timers() if answered is None else Timers.model_validate(answered)


@router.get("/triggers/runs")
def session_runs(
    session_id: str, request: Request, _: CurrentDevice,
    limit: Annotated[int, Query(ge=1, le=MAX_RUNS_PAGE)] = SHOWN_RUNS,
    before: Annotated[int | None, Query(description="only runs older than this one's `id`")] = None,
) -> list[TriggerRun]:  # fmt: skip
    """The timers' runs that went to one session, newest first, for its conversation: also of a trigger renamed or
    aimed elsewhere since. On a node: its hub's (none from a hub before timers)."""
    asked = {"op": "runs", "session": session_id, "limit": limit, "before": before}
    try:
        answered = _hubs(request, asked)
    except Invalid:
        return []
    if answered is not None:
        return [TriggerRun.model_validate(r) for r in answered]
    return _service(request).runs_in(session_id, limit, before)


@router.get("/triggers")
def list_triggers(request: Request, _: CurrentDevice) -> list[Trigger]:
    """Every trigger (on a node: its hub's)."""
    answered = _hubs(request, {"op": "list"})
    if answered is not None:
        return [Trigger.model_validate(t) for t in answered]
    return _told(_store(request).all(), _service(request), request.app.state.team_tasks)


@router.post("/triggers", status_code=201)
def create_trigger(body: NewTrigger, request: Request, device: CurrentDevice, audit: Audit) -> TriggerCreated:
    """A new trigger, and its secret, shown this once (a timer, with a `plan`: none). The owner's: approved as
    made."""
    secret: str | None = None
    if body.plan is not None:
        if not _service(request).keeps_timers():
            raise Conflict("timers are kept on the hub: make it there")
        trigger = _service(request).planner.create(body, body.plan, device.name)
    else:
        trigger, secret = _service(request).planner.from_outside(body, device.name)
    audit.record(device.name, "trigger_create", trigger.id, trigger.name)
    return TriggerCreated(trigger=_shown(request, trigger), secret=secret)


@router.post("/triggers/check")
def check_trigger(body: TriggerCheck, request: Request, _: CurrentDevice) -> TriggerChecked:
    """What a trigger by what sessions do would come to, before it is saved: the triggers it would go round with, and
    whether saving it is refused, as it goes to a session it names. Nothing is saved or sent. 409 where
    `Timers.level` is below 3."""
    service = _service(request)
    if not service.keeps_timers():
        raise Conflict("timers are kept on the hub: make it there")
    if service.around is None or not service.planner.events_too:
        raise Conflict(NO_EVENTS)
    return service.around.check(body)


@router.get("/triggers/{trigger_id}")
def get_trigger(trigger_id: str, request: Request, _: CurrentDevice) -> Trigger:
    return _shown(request, _store(request).get(trigger_id))


@router.patch("/triggers/{trigger_id}")
def update_trigger(
    trigger_id: str, body: TriggerPatch, request: Request, device: CurrentDevice, audit: Audit
) -> Trigger:
    """The owner's change: an approved trigger stays approved (its approval now binds to this). An agent's timer
    becomes the owner's as `Origin` says."""
    trigger = _service(request).planner.change(trigger_id, body, device.name)
    audit.record(device.name, "trigger_update", trigger_id, trigger.name)
    return _shown(request, trigger)


@router.post("/triggers/{trigger_id}/approve", responses={409: {"description": "it changed since the owner saw it"}})
def approve_trigger(
    trigger_id: str, body: ApproveTrigger, request: Request, device: CurrentDevice, audit: Audit
) -> Trigger:
    """The owner approves it as they saw it (`content`; changed since, or `plan.events` not shown: 409, nothing
    approved). An agent's trigger fires only once approved. Only a device: never through MCP."""
    trigger = _service(request).planner.approve(trigger_id, device.name, body.content, body.events_shown)
    audit.record(device.name, "trigger_approve", trigger_id, trigger.name)
    return _shown(request, trigger)


@router.post("/triggers/{trigger_id}/reject")
def reject_trigger(trigger_id: str, request: Request, device: CurrentDevice, audit: Audit) -> Trigger:
    """The owner says no: its firings are logged as not_approved, and nothing is delivered."""
    trigger = _store(request).decide(trigger_id, "rejected", device.name)
    audit.record(device.name, "trigger_reject", trigger_id, trigger.name)
    return _shown(request, trigger)


@router.delete("/triggers/{trigger_id}", status_code=204)
def delete_trigger(trigger_id: str, request: Request, device: CurrentDevice, audit: Audit) -> None:
    _store(request).delete(trigger_id)
    audit.record(device.name, "trigger_delete", trigger_id, "")


@router.post("/triggers/{trigger_id}/secret")
def rotate_secret(trigger_id: str, request: Request, device: CurrentDevice, audit: Audit) -> TriggerSecret:
    """A new secret, shown this once; the old one no longer fires it. A timer has none (409)."""
    store = _store(request)
    if store.get(trigger_id).plan is not None:
        raise Conflict("a timer takes no events: it has no secret")
    secret = store.rotate(trigger_id)
    audit.record(device.name, "trigger_secret", trigger_id, "rotated")
    return TriggerSecret(secret=secret)


@router.get("/triggers/{trigger_id}/firings")
def trigger_firings(trigger_id: str, request: Request, _: CurrentDevice) -> list[Firing]:
    """Its last firings, newest first, whatever became of each."""
    return _store(request).firings(trigger_id)


@router.get("/triggers/{trigger_id}/runs")
def trigger_runs(
    trigger_id: str, request: Request, _: CurrentDevice,
    limit: Annotated[int, Query(ge=1, le=MAX_RUNS_PAGE)] = SHOWN_RUNS,
    before: Annotated[int | None, Query(description="only runs older than this one's `id`")] = None,
) -> list[TriggerRun]:  # fmt: skip
    """A timer's runs, newest first, skipped ones too; the newest 500 are kept. Empty for a trigger from outside
    (its `firings`)."""
    store = _store(request)
    store.get(trigger_id)
    return store.runs.of(trigger_id, limit, before)


@router.get("/triggers/{trigger_id}/watched")
def trigger_watched(trigger_id: str, request: Request, _: CurrentDevice) -> list[WatchedThere]:
    """Every session it goes by, as many as `Trigger.watched` counts and in that order. Empty for a timer and for one
    from outside."""
    trigger, around = _store(request).get(trigger_id), _service(request).around
    return around.watched(trigger) if around is not None else []


@router.post("/triggers/{trigger_id}/full-pace", responses={409: {"description": "it is paused"}})
def full_pace(trigger_id: str, request: Request, device: CurrentDevice, audit: Audit) -> Trigger:
    """It goes off as often as before it was slowed down (`slowed`), and what it ran without the owner is counted from
    now. One that is not slowed stays as it is."""
    trigger = _service(request).planner.full_pace(trigger_id)
    audit.record(device.name, "trigger_full_pace", trigger_id, trigger.name)
    return _shown(request, trigger)


@router.post(
    "/triggers/{trigger_id}/run", status_code=201,
    responses={409: {"model": ConflictResponse, "description": "not a timer, paused or ended, or a run of it waits or "
                     "goes already; code `owner_wrote`: it starts its session fresh, and the owner wrote there within "
                     "the hour. Nothing was done: ask them, then send that time back"}},
)  # fmt: skip
def run_trigger(
    trigger_id: str, request: Request, device: CurrentDevice, audit: Audit, body: RunNow | None = None
) -> TriggerRun:
    """Run now: a timer's run as its plan would make one, once its session is idle. The plan does not move, and
    the run does not count for its end. With a fresh start first it does not wait for an hour of quiet, but asks (409
    `owner_wrote`). One that waits for that hour already goes now, once confirmed."""
    run = _service(request).planner.run_now(trigger_id, body.owner_wrote_at if body else None)
    audit.record(device.name, "trigger_run", trigger_id, run.name)
    return run


@router.post("/triggers/{trigger_id}/test")
def test_trigger(trigger_id: str, body: TestFire, request: Request, device: CurrentDevice, audit: Audit) -> Firing:
    """Fires it with a sample payload, through all its rules and its action (logged as a test). A timer takes no
    events (409): it has Run now (`run`)."""
    trigger = _store(request).get(trigger_id)
    size = _size(body.payload)
    firing = _service(request).fire(trigger, body.payload, body.key, "test", size)
    audit.record(device.name, "trigger_fire", trigger_id, f"test {firing.outcome}")
    return firing


@dataclass(frozen=True)
class Firer:
    actor: str  # as the audit says it
    session_id: str | None = None  # a session by its own token: it fires only its project's (`may_fire`)


def require_firer(request: Request, tokens: Annotated[TokenService, Depends(get_token_service)]) -> Firer:
    """Who fires one by name: a session by its own token (`MUXTOWER_MCP_TOKEN`, which `muxtower trigger` sends when
    set: an agent's watcher script needs no other), or a device's (the CLI's)."""
    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and (parsed := parse_session_token(presented)):
        if request.app.state.sessions.holds_token(*parsed):
            return Firer(f"session {parsed[0]}", parsed[0])
    return Firer(require_device(request, tokens).name)


def _fires(trigger: Trigger, session_id: str | None, teams: TeamService | None) -> None:
    if session_id is not None and (teams is None or not may_fire(trigger, session_id, teams.find)):
        raise Conflict(f"{trigger.name} is not a trigger of your project, nor one you made")


@router.post("/triggers/fire-by-name")
def fire_by_name(
    body: FireByName, request: Request, firer: Annotated[Firer, Depends(require_firer)], audit: Audit
) -> Firing:
    """`muxtower trigger <name>`: a script's, the owner's own or an agent's watcher (a session's own token, or this
    machine's CLI's): a session fires only one of its project's, or one it made (409). One an agent made fires
    nothing until the owner approved it, and a timer takes no events (409). On a node, fired by its hub, which
    keeps the triggers."""
    asked = {"op": "fire", "body": body.model_dump(mode="json")}
    if firer.session_id is not None:
        asked["session"] = firer.session_id  # the hub decides for it (a hub from before this fires any)
    answered = _hubs(request, asked)
    if answered is not None:
        return Firing.model_validate(answered)
    trigger = _store(request).by_name(body.name)
    _fires(trigger, firer.session_id, request.app.state.teams)
    trigger, firing = _fire_by_name(_store(request), _service(request), body)
    audit.record(firer.actor, "trigger_fire", trigger.id, f"cli {firing.outcome}")
    return firing


async def _fire(request: Request, trigger_id: str, secret: str | None, key: str | None) -> Firing:
    store = _store(request)
    if not secret or not await asyncio.to_thread(store.secret_matches, trigger_id, secret):
        raise NotFound("no such trigger")  # a wrong secret is told nothing more
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise Invalid(f"an event carries at most {MAX_BODY // 1024} KB")
    payload: Any
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw.decode(errors="replace")  # plain text: taken as it is
    trigger = await asyncio.to_thread(store.get, trigger_id)
    # Off the event loop (as every database read): an action may take a while (a session started elsewhere).
    firing = await asyncio.to_thread(_service(request).fire, trigger, payload, key, "webhook", len(raw))
    audit = request.app.state.audit
    await asyncio.to_thread(audit.record, "webhook", "trigger_fire", trigger_id, f"webhook {firing.outcome}")
    return firing


@router.post(
    "/triggers/{trigger_id}/fire",
    responses={404: {"description": "no such trigger, or not its secret"}},
    openapi_extra={"requestBody": {"content": {"application/json": {"schema": {}}, "text/plain": {"schema": {}}}}},
)
async def fire(
    trigger_id: str,
    request: Request,
    secret: Annotated[str | None, Header(alias=SECRET_HEADER)] = None,
    key: str | None = None,
) -> Firing:
    """An event from outside (a webhook): JSON or text, at most 64 KB; `?key=` for its dedupe key. Fired by
    the trigger's secret (the header), never by a device's token. A timer takes none (409)."""
    return await _fire(request, trigger_id, secret, key)


@router.post(
    "/triggers/{trigger_id}/fire/{secret}", responses={404: {"description": "no such trigger, or not its secret"}}
)
async def fire_with_path_secret(trigger_id: str, secret: str, request: Request, key: str | None = None) -> Firing:
    """For a sender that cannot set a header: the secret in the path (it shows in proxy logs; prefer the
    header)."""
    return await _fire(request, trigger_id, secret, key)
