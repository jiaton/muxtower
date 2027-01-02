"""The link between a node and its hub: JSON text frames over one WebSocket the node opens.

Three kinds of frame, in both directions:
- a request  {"id": 7, "method": "approve", "params": {...}}
- its answer {"id": 7, "result": ...} or {"id": 7, "error": {"status": 409, "message": "..."}}
- an event   {"event": "sessions", "data": {...}}, which is not answered

The node speaks first (`hello`), then sends `sessions` (every one of its sessions, whole, whenever any
changes: idempotent, so a reconnect needs no catching up), `conversation` (new items, as its own stream
has them), `screen` (frames of the screens the hub watches) and `running` (which Remote Control
sessions have their Claude Code process there: `processes.py`), `usage` (what its daemon uses) and
`plan_usage` (the plans its CLIs are signed into, `subscriptions/`: `PlanReports`, whole each time; its
per-account fields and `logins` came later, as additions an older hub ignores) and `security` (its security
incidents, `security/`: a list of `IncidentSummary`, whole each time; the hub tells the owner) and `offers`
(every way it answers, `offers/`: `Offers`, whole, on every link and when they change) and `wrote_to` (one of
its sessions typed at once into another of its own: {"from", "to"}, nothing of the text); a peer ignores
events it does not know. The hub tells it `plan_usage` too (`PlanUsageSetting`: whether to read them
at all; a node whose hub never said reads none, so an older hub is never sent what it cannot keep), and
`plan_approval` (which choice of a plan Approve picks, `approval/plans.py`).
The hub asks the node to act on its sessions with requests named like the daemon's own API (`METHODS`), and
tells it first which version it runs (`hub`: `update.py`). Errors travel as HTTP statuses and come out on
the other side as the same exception, so a 409 from a node is a 409 from the hub. Since protocol 2 the node
asks the hub too (`HUB_METHODS`): its sessions' team tools (`my_team`, `send_task`…) are answered by the hub,
which sees every session.

PROTOCOL is raised only by a change an older peer cannot read (a new event or field is not one). A side
may keep speaking older protocols, back to OLDEST: the link speaks the older of the two sides'
PROTOCOLs, and the hub refuses a node only when that is older than either side still speaks (`agree`).
So a release that raises PROTOCOL but keeps OLDEST asks no node to update; raising OLDEST does."""

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidatorFunctionWrapHandler, field_validator

from muxtower.agents.account_models import AccountInfo
from muxtower.errors import (
    Conflict,
    ConflictResponse,
    Forbidden,
    Gone,
    Invalid,
    NotFound,
    NotMedia,
    TooLarge,
    TooManyRequests,
    Unauthorized,
    Unavailable,
)
from muxtower.nodes.by_hand import InstallFacts
from muxtower.runtimes.models import RuntimeInfo
from muxtower.security.models import NotAGuess
from muxtower.sessions.models import CreateSession

# The link version each method came in; one not listed every version speaks. A new method adds its row here and
# raises PROTOCOL to it.
METHOD_SINCE = {
    "owner_input": 3, "resolve_held_input": 3, "send_if_no_dialog": 3,
    "account_logins": 4, "start_account_login": 4, "account_login_screen": 4, "account_login_input": 4,
    "resolve_unsent": 5,
    "interrupt": 6,
    "session_usage": 7,
    "fresh_start": 8,
    "side_chat": 9,
    "send_held_input": 10,
    "box_state": 11,
    "list_folders": 12,
    "thinking": 12,
    "restricted_approve": 13, "restricted_input": 13,
    "linked_file": 14,
    "owner_wrote": 16,
    "resume_after_limit": 17,
}  # fmt: skip
# What a node's agent gives `create_trigger` and `change_trigger` for a timer: a hub from before drops the fields
# unsaid and would make a trigger for outside events, so the node refuses them itself (`nodes/client.py`).
TIMERS_SINCE = 15
TIMER_ARGS = frozenset({"at", "every", "daily", "until", "fresh"})
TIMER_ACTIONS = frozenset({"nothing_new", "done"})
# What a node's agent gives `create_trigger` for a timer that does not simply go into its own session: a hub from before
# drops them unsaid and would make a plain one of it. It also reads none of the words such timers are told with
# (`triggers/routes.py` leaves them out for an older node).
PLACES_SINCE = 16
PLACE_ARGS = frozenset({"new_session", "only_push"})  # `fresh` and `to` it refuses itself
# Triggers set off by what sessions do: an older node cannot read how they stand, and tells of no `wrote_to`.
EVENTS_SINCE = 18
# What a node's agent gives `create_trigger` for one of those: a hub from before would make a plain trigger of it.
EVENT_ARGS = frozenset({"when_session", "on"})
# A text longer than `MAX_TEXT` by its head (`HeadedInput`): an older node refuses it, so it is not sent there.
HEADED_SINCE = 19
# `send_if_no_dialog`'s answer, beside true and false, to a `key` whose typing was begun there and never ended. Only a
# hub that gave the key gets it; an older node reads no key.
MAYBE_TYPED = "maybe_typed"
PROTOCOL = 19
assert PROTOCOL == max(*METHOD_SINCE.values(), TIMERS_SINCE, PLACES_SINCE, EVENTS_SINCE, HEADED_SINCE)
OLDEST = 1  # the oldest it still speaks
MAX_FRAME_BYTES = 16 * 1024 * 1024
CLOSE_REVOKED = 4401  # the hub no longer knows this node: it should stop trying
CLOSE_INCOMPATIBLE = 4400

# What the hub may ask of a node.
METHODS = frozenset({
    "conversation", "screen", "watch_screen", "unwatch_screen", "input", "approve", "deny", "resize",
    "release_size", "update", "terminate", "archive", "mark_read", "detect_folder", "create", "image", "recover",
    "resume_archived", "search", "search_status", "accept_suggestion", "send_now",
    "settings", "set_settings", "mint_token", "revoke_token", "names", "default_folder", "ended_bridges",
    "carries", "attachment", "place", "claude_conversation", "shared", "media", "owner_input", "resolve_held_input",
    "send_if_no_dialog", "account_logins", "start_account_login", "account_login_screen", "account_login_input",
    "resolve_unsent", "interrupt", "session_usage", "fresh_start", "side_chat", "send_held_input",
    "box_state", "list_folders", "thinking", "restricted_approve", "restricted_input",
    "linked_file", "owner_wrote", "resume_after_limit",
})  # fmt: skip


def supports(version: int, method: str) -> bool:
    """Whether a link speaking `version` knows `method`."""
    return version >= METHOD_SINCE.get(method, OLDEST)


# place: the project a folder there belongs to, read from git there (`teams/remote_places.py`); read only.
# media: an image or a video one of its sessions' conversations shows (`nodes/media.py`): `stat`, or `read` a piece
# of at most 700 KB; read only.
# shared: a file one of its sessions shared (`shared/`): `stat`, or `read` a piece of at most 1 MB; read only.
# session_usage: a session's token usage in detail, read there (`tokens/`); read only. An older node's sessions
# have none (and no `Session.context`).
# list_folders: the folders there matching a path being typed (`folders/`); read only. An older node lists none.
# thinking: a thought of one of its sessions' conversations, whole (`sessions/thoughts.py`); read only.
# linked_file: a file one of its sessions' agents linked in a reply (`nodes/linked_file.py`): `stat`, or `read` a piece
# of at most 700 KB; read only. An older node's sessions have no `Capabilities.linked_files`.
# owner_wrote: the owner just handed a Todo item to one of its sessions: their words (`sessions/owner_words.py`), by the
# node's own clock. An older node is not told: it keeps no such time.
# resume_after_limit: whether one of its sessions can be resumed after its usage limit (`check_only`), or that it be.
# The node looks, and types its own line, no word of which comes from the hub (`sessions/limit_resume.py`). An older
# node's sessions have no `Capabilities.resumes_limit`.
# claude_conversation: a Remote Control session's conversation there, before it is continued in a terminal
# (`continuing/place.py`); read only.

# What a node may ask of its hub (protocol 2): one of its sessions calls a team tool.
# chip_groups, project_order, project_colours: the app's groups, order and colours of projects (`chips/`);
# triggers: their list and `muxtower trigger` (`triggers/`); inbox: the owner's Inbox (`inbox/`);
# slash_commands: the slash commands the owner sent, to suggest again (`slash/`); team_trust: a session's team
# folders, that it trusted one, and the owner's per-project switch (`teamtrust/routes.py`). A hub from before
# answers "unknown method": the node then trusts nothing for the owner, who answers. fresh_start_failed: take a
# failed fresh start of one of its sessions (`failures.py`), asked again until it is answered; a hub from before is
# sent the event of that name, which nothing answers.
HUB_METHODS = frozenset({
    "team_tool", "chip_groups", "project_order", "project_colours", "playbook", "triggers", "inbox", "slash_commands",
    "team_trust", "fresh_start_failed",
})  # fmt: skip
TEAM_TOOLS = frozenset({"my_team", "set_role", "set_project", "fresh_start", "send_task", "read_playbook", "add_todo"})
# An agent's own triggers (`triggers/tools.py`), kept on the hub.
TRIGGER_TOOLS = frozenset({"create_trigger", "list_triggers", "change_trigger"})
# Tools that list or start sessions on every machine: a node asks its hub, which sees them all (`mcp/reach.py`).
LISTING_TOOLS = frozenset({"list_sessions", "start_session", "list_events", "versions"})
# Tools on a session another machine runs: a node asks its hub, which reaches every session (`mcp/reach.py`).
REACH_TOOLS = frozenset({
    "send_message", "approve", "deny", "interrupt", "read_session", "watch_session", "unwatch_session",
    "rename_session", "archive_session",
})  # fmt: skip

ERRORS: dict[int, type[Exception]] = {
    400: Invalid, 401: Unauthorized, 403: Forbidden, 404: NotFound, 409: Conflict, 410: Gone, 413: TooLarge,
    415: NotMedia, 429: TooManyRequests, 502: Unavailable,
}  # fmt: skip


class IconFrame(BaseModel):
    """A runtime's mark, for the hub to serve (`runtimes/icons.py`): checked again there, and named by its
    content there, so a node cannot put one under another's id."""

    svg: str  # its size is checked on the hub, as each one alone: one too large never fails the hello


class Hello(BaseModel):
    protocol: int
    name: str = Field(description="the node's own name for itself (the hub names it as it was joined)")
    version: str
    runtimes: list[RuntimeInfo] = Field(default_factory=list)
    platform: str | None = Field(default=None, description="sys.platform there: darwin, linux, win32")
    oldest: int | None = Field(default=None, description="the oldest protocol it still speaks (else just `protocol`)")
    url: str | None = Field(default=None, description="where the app can reach it itself (https), if anywhere")
    default_folder: str | None = Field(default=None, description="where a new session starts there when given none")
    accounts: list[AccountInfo] | None = None
    home_folder: str | None = Field(default=None, description="the home directory on this machine")
    icons: list[IconFrame] = Field(default_factory=list, description="its runtimes' marks (RuntimeInfo.icon)")
    launch_prefs: bool = Field(
        default=False,
        description="whether this node accepts CreateSession.model/effort and CreateRequest.remember_prefs",
    )
    create_cwd: bool = Field(
        default=False, description="whether this node accepts CreateSession.create_cwd (creates a missing folder)"
    )
    install: InstallFacts | None = Field(default=None, description="how muxtower was installed there (older: absent)")

    @field_validator("install", mode="wrap")
    @classmethod
    def _install_or_none(cls, value: Any, read: ValidatorFunctionWrapHandler) -> Any:
        """Only for a hint: what cannot be read (a kind this daemon does not know) never costs the link."""
        try:
            return read(value)
        except ValidationError:
            return None


class CreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request: CreateSession
    continuation_source: str | None = None
    remember_prefs: bool = False


def agree(protocol: int, oldest: int | None) -> int | None:
    """The protocol a link with a peer speaking `oldest`..`protocol` speaks, or None when there is none."""
    spoken = min(PROTOCOL, protocol)
    return spoken if spoken >= max(OLDEST, oldest or protocol) else None


def status_of(exc: Exception) -> int:
    return next((status for status, kind in ERRORS.items() if isinstance(exc, kind)), 502)


def error_of(status: int, message: str, data: Any = None) -> Exception:
    if status == 409 and data is not None:
        try:
            error = ConflictResponse.model_validate(data)
        except ValidationError:
            return Conflict(message)
        return Conflict(message, code=error.code, login=error.login)
    if status == 401:  # a peer's refusal, passed on: says nothing of this caller's credential (`security/`)
        return Unauthorized(message, NotAGuess.RELAYED)
    if status == 403:
        return Forbidden(message, NotAGuess.RELAYED)
    return ERRORS.get(status, Unavailable)(message)


def request(request_id: int, method: str, params: dict[str, Any]) -> str:
    return json.dumps({"id": request_id, "method": method, "params": params})


def answer(request_id: int, result: Any) -> str:
    return json.dumps({"id": request_id, "result": result})


def failure(request_id: int, exc: Exception) -> str:
    error = {"status": status_of(exc), "message": str(exc) or type(exc).__name__}
    if isinstance(exc, Conflict) and exc.response.code is not None:
        error["data"] = exc.response.model_dump(mode="json", exclude_unset=True)
    return json.dumps({"id": request_id, "error": error})


def event(name: str, data: Any) -> str:
    return json.dumps({"event": name, "data": data})
