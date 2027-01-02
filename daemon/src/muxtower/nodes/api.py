"""What a hub may do on this daemon (its node), by the method names of the link (`protocol.METHODS`):
the same as a device does through the API, on this daemon's own sessions. Blocking; run from a thread."""

import base64
import os
from collections.abc import Callable
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from muxtower.agents.account_login.service import AccountLogins
from muxtower.continuing.place import continuing_runtime, look
from muxtower.errors import Invalid, MaybeTyped, Unavailable
from muxtower.folders.lister import FolderLister
from muxtower.infra.audit import AuditLog
from muxtower.nodes import protocol
from muxtower.nodes.attachments import NodeUploads
from muxtower.nodes.direct_keys import DirectKeys
from muxtower.nodes.linked_file import linked_file_step
from muxtower.nodes.media import media_step
from muxtower.nodes.processes import report
from muxtower.nodes.protocol import CreateRequest
from muxtower.nodes.shared import shared_step
from muxtower.offers.models import Offers
from muxtower.security.service import IncidentService
from muxtower.sessions.archiving import Archiver
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.former_bridges import carrying
from muxtower.sessions.launcher import Launcher
from muxtower.sessions.models import InterruptResult, Session, UpdateSession
from muxtower.sessions.placement import Placements
from muxtower.sessions.ports import ClaudeProcessPort, ConversationLookup
from muxtower.settings.service import SettingsService
from muxtower.subscriptions.reader import PlanReader
from muxtower.teams.checkout import checkout
from muxtower.terminal.models import HeadedInput, Resize, Sender
from muxtower.usage.models import MachineUsage


def _json(value: Any) -> Any:
    return value.model_dump(mode="json") if isinstance(value, BaseModel) else value


def _moment(said: Any) -> datetime:
    """A time the hub names, as this computer said it: with its zone."""
    try:
        at = datetime.fromisoformat(said)
    except (TypeError, ValueError):
        at = None
    if at is None or at.tzinfo is None:
        raise Invalid("since is the time of its failure")
    return at


def _sender(params: dict[str, Any]) -> Sender:
    """Whose words the hub passes on. An older hub does not say: the owner's, as they were always taken. A word not
    known here (a newer hub's) is a teammate's, whose are let into the fewest input boxes."""
    if "sender" not in params:
        return Sender.OWNER
    try:
        return Sender(params["sender"])
    except ValueError:
        return Sender.TEAM


# What changes something here: audited as done by the hub, like a device's actions.
MUTATING = frozenset({
    "input", "approve", "deny", "update", "terminate", "archive", "create", "recover", "resume_archived",
    "accept_suggestion", "send_now", "resolve_unsent", "owner_input", "resolve_held_input", "send_if_no_dialog",
    "send_held_input",
    "interrupt", "fresh_start", "restricted_approve", "restricted_input",
})  # fmt: skip
# What changes the list here (as the same routes say for a device): the hub hears of it at once.
CHANGES_LIST = MUTATING | {"mark_read", "owner_wrote"}
MAX_FIRSTS = 1000  # first messages the hub asks after in one `carries`


class NodeApi:
    def __init__(
        self, directory: SessionDirectory, launcher: Launcher, archiver: Archiver, placements: Placements,
        audit: AuditLog, processes: ClaudeProcessPort,
    ) -> None:  # fmt: skip
        self.side_chat: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None
        self.processes = processes
        self.account_logins: AccountLogins | None = None
        self.usage_now: Callable[[], MachineUsage] | None = None  # set once the usage sampler runs
        self.plans: PlanReader | None = None  # this machine's plans (`subscriptions/`), sent to the hub
        self.incidents: IncidentService | None = None  # this daemon's security incidents, told to the hub
        self.offers: Callable[[], Offers] | None = None  # blocking: every way this daemon answers, told to the hub
        self.recover: Callable[[list[str]], list[Session]] | None = None  # set by the recovery service
        self.resume_archived: Callable[[str, str | None], Session] | None = None  # likewise
        self.search: Callable[[str, int], list[dict[str, Any]]] | None = None  # full-text, set by the app
        self.search_status: Callable[[], dict[str, Any]] | None = None
        self.settings: SettingsService | None = None  # its feature settings, which the hub may change
        self.keys: DirectKeys | None = None  # those the hub's devices get here (`direct.py`)
        self.directory = directory
        self.uploads = NodeUploads(lambda *args: directory.upload(*args))  # files the hub passes on for a message
        self.launcher = launcher
        self.archiver = archiver
        self.placements = placements
        self.audit = audit
        self.folders = FolderLister()  # asked on the event loop (`session.py`), never through `handle`

    def sessions(self) -> list[dict[str, Any]]:
        """Everything it lists itself (not what its own nodes report: a node is no hub of the hub's)."""
        return [s.model_dump(mode="json") for s in self.directory.list() if s.node is None]

    def usage(self) -> MachineUsage | None:
        return self.usage_now() if self.usage_now else None

    def running(self) -> list[dict[str, Any]]:
        """Its Claude Code processes with Remote Control on, which the hub lists itself (`processes.py`)."""
        running = self.processes.running()
        with self.directory.one_listing():
            return report(running, self.directory.checkout, self.directory.folder_paths)

    def place(self, cwd: str) -> dict[str, str] | None:
        """The project a folder here belongs to, worked out as for this daemon's own sessions (git, cached):
        {project, source}, or None when it is in no repository here. Unavailable: git did not say."""
        folder = os.path.expanduser(cwd)
        if not os.path.isabs(folder):
            return None
        found = (self.directory.placed_in or checkout)(folder)
        if not found.known:
            raise Unavailable("git did not answer in that folder")
        return None if found.source == "folder" else {"project": found.project, "source": found.source}

    def _logins(self) -> AccountLogins:
        if self.account_logins is None:
            raise Invalid("account login is not set up here")
        return self.account_logins

    def _keys(self) -> DirectKeys:
        if self.keys is None:
            raise Invalid("this node makes no direct tokens")
        return self.keys

    def mint_token(self, name: str, joining: str) -> str:
        """Apart from `handle`, as it counts over whose link it is asked: a key is for that joining only."""
        return self._keys().mint(name, joining)

    def handle(self, method: str, params: dict[str, Any]) -> Any:
        d = self.directory
        sid = str(params.get("session_id", ""))
        if method in MUTATING:
            self.audit.record("hub", method, sid or None)  # what was typed is never logged
        match method:
            case "conversation":
                around = params.get("around")
                after, limit = int(params.get("after", 0)), int(params.get("limit", 100))
                said = d.conversation(sid, after, limit, int(around) if around is not None else None)
                return _json(said.with_thoughts() if params.get("thinking") else said)
            case "thinking":
                return _json(d.thinking(sid, int(params.get("seq", 0)), str(params.get("thought", ""))))
            case "image":
                image = d.image(sid, str(params.get("path", "")))
                return {"media_type": image.media_type, "data": base64.b64encode(image.data).decode()}
            case "screen":
                return _json(d.screen(sid, int(params.get("history", 200))))
            case "input" | "restricted_input":
                body = HeadedInput.model_validate(params.get("body"))
                if method == "restricted_input" and body.text is None:
                    raise Invalid("a restricted message needs text")
                # Before protocol 13 even an MCP message could arrive marked as the owner's.
                restricted = body.text is not None and (method == "restricted_input" or params.get("owner") is not True)
                d.send_input(sid, body, sender=_sender(params), restricted=restricted)
            case "owner_wrote":  # protocol 16
                d.owner_wrote(sid)
            case "resume_after_limit":  # protocol 17
                since, check_only = _moment(params.get("since")), params.get("check_only") is not False
                if not check_only:  # only looking, which it is often asked, changes nothing
                    self.audit.record("hub", method, sid or None)
                running = params.get("though_running") is True
                return _json(d.resume_after_limit(sid, since, check_only=check_only, though_running=running))
            case "owner_input" | "send_if_no_dialog":
                try:
                    body = HeadedInput.model_validate(params.get("body"))
                except ValidationError:
                    raise Invalid("invalid owner input") from None
                if method == "send_if_no_dialog":
                    key = params.get("key")
                    try:
                        return d.send_if_no_dialog(sid, body, key=key if isinstance(key, str) else None)
                    except MaybeTyped:
                        return protocol.MAYBE_TYPED
                return d.send_or_hold(sid, body)
            case "resolve_held_input":
                type_now, unseen_ok = params.get("type_now") is True, params.get("box_unseen_ok") is True
                d.resolve_held(sid, str(params.get("input_id", "")), type_now=type_now, box_unseen_ok=unseen_ok)
            case "send_held_input":  # protocol 10
                unseen_ok, skip = params.get("box_unseen_ok") is True, params.get("skip_question")
                if skip is not None and not isinstance(skip, str):
                    raise Invalid("skip_question is a request's id")
                d.send_held(sid, str(params.get("input_id", "")), box_unseen_ok=unseen_ok, skip_question=skip)
            case "approve" | "restricted_approve":
                option, answers, expected = params.get("option"), params.get("answers"), params.get("expected")
                restricted = method == "restricted_approve" or params.get("owner") is not True
                return _json(d.approve(sid, option, answers, expected, params.get("typed"), restricted=restricted))
            case "deny":
                return _json(d.deny(sid, params.get("expected"), by_owner=params.get("owner") is True))
            case "interrupt":  # protocol 6
                return _json(InterruptResult(session_id=sid, state=d.interrupt(sid)))
            case "box_state":  # protocol 11
                return {"state": d.box_state(sid).value}
            case "fresh_start":  # protocol 8: the hub filled in its role
                message = params.get("message")
                if not isinstance(message, str):
                    raise Invalid("a fresh start needs its message")
                unseen_ok = params.get("box_unseen_ok") is True
                return _json(d.fresh_start(sid, params.get("check_only") is True, message, box_unseen_ok=unseen_ok))
            case "attachment":
                result = self.uploads.handle(sid, params)
                if params.get("step") == "finish":  # its name and size; never what is in it
                    self.audit.record("hub", "attachment", sid, f"name={result['name']} size={result['size']}")
                return result
            case "shared":
                return shared_step(d, sid, params)
            case "media":
                return media_step(d, sid, params)
            case "linked_file":  # protocol 14
                return linked_file_step(d, sid, params)
            case "accept_suggestion":
                d.accept_suggestion(sid, str(params.get("text", "")))
            case "send_now":
                d.send_now(sid)
            case "resolve_unsent":
                d.resolve_unsent(sid, str(params.get("unsent_id", "")), send=params.get("send") is True)
            case "resize":
                d.resize(sid, Resize.model_validate(params.get("body")))
            case "release_size":
                d.release_size(sid)
            case "update":
                return _json(d.update(sid, UpdateSession.model_validate(params.get("patch"))))
            case "terminate":
                d.terminate(sid)
            case "archive":
                if not self.archiver.archive(sid, by_agent=params.get("by_agent") is True):
                    return None  # only hidden here: it has no entry
                kept = self.archiver.archive_store.not_sent(sid)
                if kept is None:
                    return None
                return {"held_not_sent": kept.count, "login_input_notice_id": kept.login_notice}  # an older hub: unread
            case "recover":
                if self.recover is None:
                    raise Invalid("this node cannot start sessions again")
                started = self.recover([sid])
                return _json(started[0]) if started else None
            case "search_status":
                return self.search_status() if self.search_status else None
            case "search":
                if self.search is None:
                    return []
                return self.search(str(params.get("q") or ""), int(params.get("limit") or 20))
            case "resume_archived":
                if self.resume_archived is None:
                    raise Invalid("this node cannot start archived sessions again")
                cwd = params.get("cwd")
                return _json(self.resume_archived(sid, cwd if isinstance(cwd, str) else None))
            case "revoke_token":
                self._keys().revoke(str(params.get("name", "")))
            case "settings" | "set_settings":
                if self.settings is None:
                    raise Invalid(f"unknown method {method}")
                if method == "settings":
                    return [_json(s) for s in self.settings.views()]
                changes = params.get("values")
                if not isinstance(changes, dict):
                    raise Invalid("values: a table of settings")
                return [_json(s) for s in self.settings.change(changes, f"hub ({params.get('actor') or 'owner'})")]
            case "side_chat":
                if self.side_chat is None:
                    raise Invalid("side chat is unavailable")
                return self.side_chat(sid, params)
            case "default_folder":
                return self.settings.settings.sessions.folder() if self.settings else None
            case "session_usage":  # protocol 7
                zone = params.get("zone")
                return _json(d.token_usage(sid, zone if isinstance(zone, str) else None))
            case "names":
                return [
                    {"name": n.name, "source": n.source, "last_seen": n.last_seen.isoformat()} for n in d.names(sid)
                ]
            case "claude_conversation":  # a Remote Control session's conversation here (`continuing/place.py`)
                remote_id, agent_id, cwd = params.get("remote_id"), params.get("agent_id"), params.get("cwd")
                runtime = continuing_runtime(d.local.runtimes)
                if runtime is None:
                    raise Invalid("Continue in terminal is off on this machine: no one runtime continues it")
                resumes_with: str = runtime
                return look(
                    self.processes, remote_id if isinstance(remote_id, str) else None,
                    agent_id if isinstance(agent_id, str) else None,
                    accounts=d.local.continuation_accounts(runtime), cwd=cwd if isinstance(cwd, str) else None,
                    preflight=lambda folder, agent: d.local.preflight_resume(resumes_with, folder, agent),
                    transcript_key=d.local.transcript_key(runtime), runtime=runtime,
                ).as_json()  # fmt: skip
            case "place":  # where a folder here sits in git, for a session the hub lists itself
                return self.place(str(params.get("cwd") or ""))
            case "mark_read":
                d.mark_read(sid, True)
            case "detect_folder":
                return self.placements.detect(sid)
            case "ended_bridges":  # the hub archives them (`sessions/ended_bridges.py`)
                return self.processes.ended_bridges() if isinstance(self.processes, ConversationLookup) else {}
            case "carries":  # the hub folds a bridge on its own into the one session carrying it (`former_bridges.py`)
                firsts = params.get("firsts")
                lookup = self.processes if isinstance(self.processes, ConversationLookup) else None
                if not isinstance(firsts, list) or len(firsts) > MAX_FIRSTS or lookup is None:
                    raise Invalid("firsts: a list of first message ids")
                return carrying(d, [str(f) for f in firsts], lookup.carries)
            case "create":
                try:
                    launch = CreateRequest.model_validate(params)
                except ValidationError as exc:
                    raise Invalid("invalid create request") from exc
                if launch.request.create_cwd:
                    self.audit.record("hub", "create_folder", detail=f"cwd={launch.request.cwd or 'default'}")
                return _json(
                    self.launcher.create(
                        launch.request,
                        continuation_source=launch.continuation_source,
                        remember_prefs=launch.remember_prefs,
                    )
                )
            case "account_logins":
                return [_json(info) for info in self._logins().list()]
            case "start_account_login":
                self.audit.record("hub", "account_login")
                return _json(self._logins().start(str(params.get("runtime", "")), str(params.get("account", ""))))
            case "account_login_screen":
                runtime, account = str(params.get("runtime", "")), str(params.get("account", ""))
                return _json(self._logins().screen(runtime, account, str(params.get("attempt_id", ""))))
            case "account_login_input":
                code = params.get("text")
                if not isinstance(code, str):
                    raise Invalid("expected a login code")
                self.audit.record("hub", "account_login_input", detail=f"text chars={len(code)}")  # never the code
                runtime, account = str(params.get("runtime", "")), str(params.get("account", ""))
                self._logins().send(runtime, account, str(params.get("attempt_id", "")), code)
            case _:
                raise Invalid(f"unknown method {method}")
        return None
