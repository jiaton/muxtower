"""Hub and node endpoints. As a hub: nodes join with a pairing code (`/nodes/claim`), link
(`/nodes/link`), are listed and removed. As a node: this
daemon joins a hub (`/hub`)."""

import asyncio
import logging
from collections.abc import Callable
from functools import partial
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from muxtower import __version__
from muxtower.agents.account_models import AccountInfo
from muxtower.auth.confirm import CliAction
from muxtower.auth.deps import WS_SUBPROTOCOL, CurrentDevice, is_cli
from muxtower.auth.failed import FailedTokens
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.auth.presented import offered_protocols, subprotocol_token
from muxtower.auth.routes import ASKS, Audit, Tokens, waits
from muxtower.errors import Conflict
from muxtower.mcp.service import McpTools
from muxtower.nodes import asked, protocol
from muxtower.nodes.client import HubClient
from muxtower.nodes.direct import DirectNode
from muxtower.nodes.hub import Nodes
from muxtower.nodes.labels import MAX_LABEL, MachineLabels
from muxtower.nodes.link import NodeLink, parse
from muxtower.nodes.models import HubStatus, JoinHub, NodeClaim, NodeClaimResult, NodeInfo
from muxtower.offers.models import without_addresses
from muxtower.security.middleware import mark
from muxtower.security.models import FailureKind, NotAGuess
from muxtower.triggers import routes as trigger_routes

logger = logging.getLogger("muxtower.nodes")
router = APIRouter(prefix="/v1", tags=["nodes"])
HELLO_SECONDS = 15


def _nodes(request: Request) -> Nodes:
    nodes: Nodes = request.app.state.nodes
    return nodes


def _hub(request: Request) -> HubClient:
    client: HubClient = request.app.state.hub
    return client


NodesDep = Annotated[Nodes, Depends(_nodes)]
HubDep = Annotated[HubClient, Depends(_hub)]


@router.post("/nodes/claim")
def claim_node(body: NodeClaim, request: Request, nodes: NodesDep, audit: Audit) -> NodeClaimResult:
    """Public: a daemon redeems a pairing code made here to join as a node. Its token opens its link
    and nothing else."""
    made_by = request.app.state.pairing.redeem(body.code, request.app.state.client_address.of(request))
    name, token = nodes.claim(body.name)
    audit.record(name, "node-joined", detail="via CLI" if made_by == CLI_TOKEN_NAME else None)
    return NodeClaimResult(token=token, name=name, hub_name=request.app.state.daemon_name)


@router.get("/nodes")
def list_nodes(request: Request, device: CurrentDevice, nodes: NodesDep) -> list[NodeInfo]:
    labels: MachineLabels = request.app.state.machine_labels
    cli = is_cli(device)  # shown no address, as on GET /v1/connection
    return [
        n.model_copy(
            update={
                "label": labels.label(n.name),
                "offers": without_addresses(n.offers) if cli and n.offers else n.offers,
            }
        )
        for n in nodes.infos()
    ]


class MachineLabel(BaseModel):
    label: str | None = Field(
        description=f"1 to {MAX_LABEL} characters, no control characters; unique, and not another machine's name. "
        "Null (or the machine's own name): its name is shown again"
    )


class MachineLabelled(BaseModel):
    name: str = Field(description="the machine's name: its key, unchanged (session ids, routing, config)")
    label: str | None


@router.patch("/machines/{name}")
def label_machine(
    name: str, body: MachineLabel, request: Request, device: CurrentDevice, nodes: NodesDep, hub: HubDep, audit: Audit
) -> MachineLabelled:
    """Labels a machine, the hub's own or a node's: shown in place of its name everywhere, which stays its key. A
    node's own labels are its hub's (409 on a node)."""
    if hub.status().url:
        raise Conflict("machine labels are kept on the hub: label it there")
    state = request.app.state
    labels: MachineLabels = state.machine_labels
    old, new = labels.set(name, body.label, [state.daemon_name, *nodes.all()])
    audit.record(device.name, "machine-label", detail=f"{name}: {old or name} → {new or name}")
    state.bus.publish("sessions", None)
    return MachineLabelled(name=name, label=new)


@router.delete("/nodes/{name}", status_code=204)
def remove_node(name: str, device: CurrentDevice, nodes: NodesDep, audit: Audit) -> None:
    """Forgets a node: its link closes, its sessions leave the lists, and it can no longer link."""
    nodes.revoke(name)
    audit.record(device.name, "node-removed", detail=name)


@router.get("/hub")
def hub_status(_: CurrentDevice, hub: HubDep) -> HubStatus:
    return hub.status()


@router.post("/hub", response_model=HubStatus, responses=ASKS)
async def join_hub(body: JoinHub, request: Request, device: CurrentDevice, hub: HubDep, audit: Audit) -> Any:
    """Joins this daemon to a hub as a node, with a pairing code made on the hub. The muxtower command's may wait for
    a device's confirmation (202)."""

    def join(accepted: Callable[[], None] = lambda: None) -> HubStatus:
        status = hub.join(body.url, body.code, accepted)
        audit.record(device.name, "hub-joined", detail=body.url)
        return status

    # In a thread: it tells the owner, and a push service may take its time.
    what = f"join the hub at {body.url}"
    if (asked := await asyncio.to_thread(waits, request, device, CliAction.JOIN_HUB, what, join)) is not None:
        return asked
    if is_cli(device) and hub.store.now() is not None:  # the hub before is told, once the new one took the code
        return await asyncio.to_thread(join, partial(request.app.state.command_notices.at_once, CliAction.JOIN_HUB))
    return await asyncio.to_thread(join)


@router.delete("/hub", status_code=204, response_model=None, responses=ASKS)
def leave_hub(request: Request, device: CurrentDevice, hub: HubDep, audit: Audit) -> Any:
    """Stops reporting to the hub; the hub still lists this node (offline) until it is removed there. The muxtower
    command's may wait for a device's confirmation (202)."""

    def leave() -> None:
        hub.leave()
        audit.record(device.name, "hub-left")

    if (asked := waits(request, device, CliAction.LEAVE_HUB, "leave its hub", leave)) is not None:
        return asked
    leave()
    return None


async def _reply(ws: WebSocket, tools: McpTools, name: str, frame: dict[str, Any], version: int) -> None:
    state = ws.app.state
    triggers = partial(
        trigger_routes.answer,
        state.triggers,
        state.trigger_service,
        state.audit,
        teams=state.teams,
        tasks=state.team_tasks,
        version=version,
    )
    try:
        answer = asked.answer(
            tools,
            name,
            frame,
            state.chip_groups,
            state.playbook,
            triggers,
            state.project_order,
            state.project_colours,
            state.inbox,
            state.slash_memory,
            (state.team_marks, state.bus.publish),
            state.fresh_failures,
        )
        await ws.send_text(await answer)
    except (WebSocketDisconnect, RuntimeError):
        pass


@router.websocket("/nodes/link")
async def node_link(ws: WebSocket) -> None:
    nodes: Nodes = ws.app.state.nodes
    failed: FailedTokens = ws.app.state.failed_tokens
    token = subprotocol_token(ws)
    name = nodes.authenticate(token)
    if name is None and token.strip() and failed.hold(ws):
        # Refused before it is accepted, so answered 429 (`security/middleware.py`) and tried again later: after
        # CLOSE_REVOKED a node forgets its hub.
        mark(ws.scope, FailureKind.NODE_TOKEN)
        await ws.close(code=protocol.CLOSE_REVOKED)
        return
    await ws.accept(subprotocol=WS_SUBPROTOCOL if WS_SUBPROTOCOL in offered_protocols(ws) else None)
    if name is None:  # said after accepting, so the node can tell it apart from a gate's refusal
        mark(ws.scope, FailureKind.NODE_TOKEN if token.strip() else NotAGuess.NO_CREDENTIAL)
        await ws.close(code=protocol.CLOSE_REVOKED, reason="unknown node")
        return
    try:
        # First, so a node this hub refuses below knows which version to install (`nodes/update.py`).
        await ws.send_text(
            protocol.event(
                "hub",
                {
                    "version": __version__,
                    "protocol": protocol.PROTOCOL,
                    "oldest": protocol.OLDEST,
                    "accounts": True,
                    "launch_prefs": True,
                },
            )
        )
        # Whether its machine reads its plans (`subscriptions/`): a node reads none until its hub says so.
        await ws.send_text(protocol.event("plan_usage", {"enabled": ws.app.state.settings.plan_usage.enabled}))
        # Which choice of a plan Approve picks there (`approval/plans.py`); an older node ignores it.
        await ws.send_text(protocol.event("plan_approval", {"pick": ws.app.state.settings.approval.plan}))
        first = parse(await asyncio.wait_for(ws.receive_text(), HELLO_SECONDS)) or {}
        hello = protocol.Hello.model_validate(first.get("data") if first.get("event") == "hello" else {})
    except WebSocketDisconnect:  # gone already: there is no one to close it to
        return
    except (TimeoutError, ValidationError):
        await ws.close(code=protocol.CLOSE_INCOMPATIBLE, reason="expected hello")
        return
    if protocol.agree(hello.protocol, hello.oldest) is None:
        spoken = f"{protocol.OLDEST}..{protocol.PROTOCOL}"
        await ws.close(code=protocol.CLOSE_INCOMPATIBLE, reason=f"protocol {spoken} only")
        return

    async def hang_up(code: int) -> None:
        if code == protocol.CLOSE_REVOKED:  # removed here (`Nodes.revoke`): this link's token was right
            mark(ws.scope, NotAGuess.REMOVED)
        await ws.close(code=code)

    link = NodeLink(name, ws.send_text, hang_up)
    watched = nodes.take(name, link, hello)
    # Beside the reading, not before it: uvicorn stops reading a socket while a frame waits unread, so a
    # welcome waiting on the database (or on the node's answers, which only this loop reads) would leave the
    # node's pings unanswered and its link dropped.
    welcome = asyncio.create_task(nodes.welcome(name, link, watched)) if watched is not None else None
    if welcome is not None:
        welcome.add_done_callback(_logged)
    try:
        while not link.closed:
            frame = parse(await ws.receive_text())
            if frame is None:
                continue
            if frame.get("event") == "accounts":
                try:
                    link.accounts = TypeAdapter(list[AccountInfo]).validate_python(frame.get("data"))
                except ValidationError:
                    logger.warning("node %s sent an invalid account advertisement", name)
            elif "event" in frame:
                nodes.on_event(name, str(frame["event"]), frame.get("data"))
            elif "method" in frame and "id" in frame:  # the node asks (protocol 2)
                asyncio.create_task(_reply(ws, ws.app.state.mcp, name, frame, hello.protocol))
            elif "id" in frame:
                link.answered(frame)
    except (WebSocketDisconnect, RuntimeError):  # gone, or hung up from here (removed, replaced)
        pass
    finally:
        if welcome is not None:
            welcome.cancel()
        nodes.detach(name, link)


def _logged(task: "asyncio.Task[None]") -> None:
    if not task.cancelled() and (exc := task.exception()) is not None:
        logger.warning("welcoming a node failed: %s", exc, exc_info=exc)


class DirectUrl(BaseModel):
    direct_url: str | None = Field(description="https; null: the address the node reports")


@router.patch("/nodes/{name}", status_code=204)
def set_direct_url(name: str, body: DirectUrl, request: Request, device: CurrentDevice, audit: Audit) -> None:
    """The owner's address for reaching a node itself while the hub is down, over the one it reports."""
    request.app.state.direct.set_url(name, body.direct_url)
    audit.record(device.name, "node-address", detail=f"{name}={body.direct_url}")


@router.post("/nodes/direct")
def direct_tokens(request: Request, device: CurrentDevice, tokens: Tokens, audit: Audit) -> list[DirectNode]:
    """For this device: each connected node's address and a device token of its own, to reach it directly
    while the hub is down (made anew each time; revoking this device here revokes them)."""
    found: list[DirectNode] = request.app.state.direct.tokens(device.name, partial(tokens.still, device))
    audit.record(device.name, "direct-tokens", detail=", ".join(d.node for d in found) or "none")
    return found
