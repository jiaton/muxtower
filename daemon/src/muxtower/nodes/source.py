"""The sessions of this daemon's nodes, as a session source like any other (`SessionSourcePort`), plus
what only a daemon can do to them (screens, input, resizing, stopping, starting one).

Ids: a Remote Control session has one id wherever it is listed (the account's), so it keeps it, and the
same session reported by this daemon's own Remote Control source and by a node is one session. It is
the node's when its agent runs there (the node has its process, its terminal, its transcript), else it
stays with the source here. Every other session is "<node>~<its id>" (`~` is in no node name).

Every call is blocking, from a request thread: it is handed to the link on the event loop and waited
for. A node that is offline answers nothing; its sessions are listed from its last report, read only."""

import asyncio
import base64
import json
import logging
from collections.abc import Callable
from datetime import datetime
from functools import partial
from typing import Any

from muxtower.approval.models import ApprovalResult
from muxtower.continuing.ports import Place
from muxtower.errors import Conflict, ConflictCode, Invalid, MaybeTyped, NotFound, TooLarge
from muxtower.nodes.hub import Node, Nodes
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import HEADED_SINCE, MAX_FRAME_BYTES, MAYBE_TYPED, supports
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState, Queue, RuntimeInfo
from muxtower.sessions.images import ImageFile, typed
from muxtower.sessions.launch_prefs import remember_pick
from muxtower.sessions.limit_resume import RESUME_SECONDS, Resumed
from muxtower.sessions.models import (
    Capabilities,
    Conversation,
    ConversationNews,
    CreateSession,
    FreshStartMessage,
    InterruptResult,
    Session,
    UpdateSession,
)
from muxtower.sessions.names import NameSeen
from muxtower.sessions.ports import HeldNotSent, PaneInputSource, SessionSource
from muxtower.sessions.request_ids import RequestChanged, told_id
from muxtower.sessions.thoughts import Thinking
from muxtower.terminal.models import MAX_TEXT, ImageInput, Resize, Screen, Sender, SendInput
from muxtower.tokens.models import SessionUsage

logger = logging.getLogger("muxtower.nodes")

SEPARATOR = "~"
CALL_SECONDS = 20.0
WROTE_SECONDS = 5.0  # the owner's tap waits for it
CREATE_SECONDS = 45.0
FRAME_ROOM = 64 * 1024  # of a frame, for what goes around a request
CARRIES_SECONDS = 30.0  # a node reads its transcripts' first lines (cached after the first time)
OFFLINE = Capabilities(screen=False, conversation=False, keys=[], resize=False, terminate=False, rename=False)

# What a node from before `ConflictCode.REQUEST_CHANGED` says when the request named is gone, or none waits.
NOT_WAITING = ("already answered where it runs", "nothing to approve", "nothing to answer", "nothing is waiting")
NO_SIDE_CHAT = {"side_chat": None, "side_chat_cost_note": None}


def hub_id(node: str, session: Session) -> str:
    return session.id if session.source == SessionSource.REMOTE_CONTROL else f"{node}{SEPARATOR}{session.id}"


MAX_NOTICE = 64  # characters of a notice's id: 32 as nodes make them


def _not_sent(session_id: str, answer: Any) -> HeldNotSent | None:
    """A node's answer to `archive`. None: it said nothing (an older one), or nothing that makes sense: the session is
    archived there by now, so that never fails its archive here."""
    if answer is None:
        return None
    if isinstance(answer, dict) and "login_input_notice_id" in answer:
        count, notice = answer.get("held_not_sent"), answer["login_input_notice_id"]
        known = notice is None or (isinstance(notice, str) and 0 < len(notice) <= MAX_NOTICE)
        if type(count) is int and count >= 0 and known:
            return HeldNotSent(count, notice)
    logger.warning("session %s: its node did not say rightly how many held messages were not sent", session_id)
    return None


class NodeOutdated(Conflict):
    """The node's muxtower predates what the hub asks of it (a method: `protocol.METHOD_SINCE`)."""

    def __init__(self, name: str, what: str = "this") -> None:
        super().__init__(f"Update the node {name}: its muxtower is too old for {what}.")


def _takes_length(link: NodeLink, body: SendInput) -> None:
    """TooLarge for a text an older node would refuse, before it is sent there."""
    if len(body.text or "") > MAX_TEXT and link.protocol_version < HEADED_SINCE:
        raise TooLarge(
            f"{link.name} runs an older muxtower, which takes at most {MAX_TEXT} characters, the line that says who "
            "it is from among them. Update it, or send less"
        )


class NodeSource(PaneInputSource):
    runtime: str | None = None  # its sessions run whatever each node's say (`Session.runtime`)

    def __init__(self, nodes: Nodes, resume_flags: Callable[[str], list[str]] = lambda _: []) -> None:
        self.nodes = nodes
        self.resume_flags = resume_flags
        nodes.listed_as = self.listed_as
        # Whether another source here lists a session too (set by the directory), so a Remote Control
        # session that runs nowhere near a node stays with the source here.
        self.elsewhere: Callable[[str], bool] = lambda _: False

    # --- which node ---------------------------------------------------------------------------

    def _copies(self, session_id: str) -> list[tuple[Node, Session]]:
        nodes = list(self.nodes.all().items())
        if SEPARATOR in session_id:
            name, local = session_id.split(SEPARATOR, 1)
            node = dict(nodes).get(name)
            found = node.sessions.get(local) if node else None
            return [(node, found)] if node and found and found.source != SessionSource.REMOTE_CONTROL else []
        return [
            (node, s) for _, node in nodes
            if (s := node.sessions.get(session_id)) and s.source == SessionSource.REMOTE_CONTROL
        ]  # fmt: skip

    def _resolve(self, session_id: str) -> tuple[Node, Session] | None:
        copies = self._copies(session_id)
        if not copies:
            return None
        hosted = [c for c in copies if c[1].on_host]
        if hosted:
            return max(hosted, key=lambda c: c[0].online)
        if SEPARATOR in session_id or not self.elsewhere(session_id):
            return max(copies, key=lambda c: c[0].online)
        return None

    def _require(self, session_id: str) -> tuple[Node, Session]:
        found = self._resolve(session_id)
        if found is None:
            raise NotFound(f"unknown session {session_id}")
        return found

    def view(self, node: Node, session: Session) -> Session:
        update: dict[str, object] = {"id": hub_id(node.record.name, session), "node": node.record.name}
        update["continues"] = None  # the hub's own word, worked out here
        if (asked := session.pending) and asked.request_id is None and asked.state in APPROVABLE_STATES:
            # Compat for a node from before 0.1.425, whose permissions have no id: made of what it told, so that an
            # answer from a list gone old is refused here. The node takes no notice of it.
            update["pending"] = asked.model_copy(update={"request_id": told_id(asked)})
        if not node.online:
            update.update(offline=True, capabilities=OFFLINE, needs_attention=False)
            update.update(can_auto_approve=False, queue=Queue.NONE, background_tasks=[])
        elif node.link is not None and not supports(node.link.protocol_version, "interrupt"):
            # Compat for a node below protocol 6 (and before its hello): a screen session is interrupted with
            # Escape as a key, as before (`interrupt`). Goes when nodes/protocol.py OLDEST reaches 6.
            caps = session.capabilities
            update["capabilities"] = caps.model_copy(update={"interrupt": caps.screen, "fresh_start": False})
        elif node.link is not None and not supports(node.link.protocol_version, "fresh_start"):
            # A node below protocol 8 cannot be asked to start one fresh, whatever its list says.
            update["capabilities"] = session.capabilities.model_copy(update={"fresh_start": False})
        view = session.model_copy(update=update)
        if view.capabilities.linked_files and (
            node.link is None or not supports(node.link.protocol_version, "linked_file")
        ):
            caps = view.capabilities.model_copy(update={"linked_files": False})
            view = view.model_copy(update={"capabilities": caps})
        if view.capabilities.resumes_limit and (
            node.link is None or not supports(node.link.protocol_version, "resume_after_limit")
        ):
            caps = view.capabilities.model_copy(update={"resumes_limit": False})
            view = view.model_copy(update={"capabilities": caps})
        if view.capabilities.side_chat and (node.link is None or not supports(node.link.protocol_version, "side_chat")):
            return view.model_copy(update={"capabilities": view.capabilities.model_copy(update=NO_SIDE_CHAT)})
        return view

    def listed_as(self, name: str, session: Session) -> str | None:
        found = self._resolve(hub_id(name, session))
        listed = found is not None and found[0].record.name == name and found[1].id == session.id
        return hub_id(name, session) if listed else None

    def owns(self, session_id: str) -> bool:
        return self._resolve(session_id) is not None

    def away(self, session_id: str) -> bool:
        """Whether it is of a computer whose link is down, or whose list has not come over it yet: that it is not listed
        says nothing then."""
        name, _, its_own = session_id.partition(SEPARATOR)
        return bool(its_own) and not self.nodes.reporting().get(name, True)

    def views(self) -> list[Session]:
        nodes = list(self.nodes.all().values())
        out = []
        for node in nodes:
            for session in list(node.sessions.values()):
                found = self._resolve(hub_id(node.record.name, session))
                if session.node is None and found is not None and found[0] is node and found[1] is session:
                    out.append(self.view(node, session))
        return out

    def kept_lists(self) -> dict[str | None, frozenset[str]]:
        """`Nodes.kept_lists`, by the ids used here: also of one that another copy hides."""
        return {name: frozenset(hub_id(name, s) for s in kept) for name, kept in self.nodes.kept_lists().items()}

    def get(self, session_id: str) -> Session:
        return self.view(*self._require(session_id))

    def node_of(self, session_id: str) -> str | None:
        found = self._resolve(session_id)
        return found[0].record.name if found else None

    # --- calls --------------------------------------------------------------------------------

    def _call(
        self, session_id: str, method: str, params: dict[str, Any] | None = None, timeout: float = CALL_SECONDS
    ) -> Any:
        node, session = self._require(session_id)
        return self.call(node.record.name, method, {"session_id": session.id, **(params or {})}, timeout)

    def call(self, name: str, method: str, params: dict[str, Any], timeout: float = CALL_SECONDS) -> Any:
        link = self.nodes.link_of(name)
        return self._call_link(link, method, params, timeout)

    def _call_link(self, link: NodeLink, method: str, params: dict[str, Any], timeout: float) -> Any:
        if not supports(link.protocol_version, method):
            raise NodeOutdated(link.name)
        loop = self.nodes.loop
        if loop is None:
            raise Conflict(f"{link.name} is offline")
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            raise RuntimeError("a node call would block the event loop")
        return asyncio.run_coroutine_threadsafe(link.call(method, params, timeout), loop).result(timeout + 5)

    def ended_bridges(self) -> dict[str, dict[str, str]]:
        """Per node online: the Remote Control sessions of its muxtower sessions whose agent has ended, each
        to the first 8 of its session's id there (`ClaudeProcesses.ended_bridges`). A node too old to tell,
        or not answering, tells nothing."""
        found: dict[str, dict[str, str]] = {}
        for name, node in self.nodes.all().items():
            if not node.online:
                continue
            try:
                answer = self.call(name, "ended_bridges", {})
            except Exception as exc:  # noqa: BLE001 - an older node, or one gone a moment
                logger.info("%s did not say which bridges ended: %s", name, exc)
                continue
            if isinstance(answer, dict):
                found[name] = {str(k): str(v) for k, v in answer.items()}
        return found

    def carrying(self, firsts: list[str]) -> dict[str, list[str]]:
        """Each of these first messages to the sessions, on the nodes online, whose transcript there carries
        it (`former_bridges.carrying`), by their ids here: one call per node, the firsts in one batch. A node
        too old to tell, or not answering in time, tells nothing."""
        found: dict[str, list[str]] = {}
        for name, node in self.nodes.all().items():
            if not node.online:
                continue
            try:
                answer = self.call(name, "carries", {"firsts": firsts}, CARRIES_SECONDS)
            except Exception as exc:  # noqa: BLE001 - an older node, or one gone a moment
                logger.info("%s did not say which sessions carry earlier bridges: %s", name, exc)
                continue
            if not isinstance(answer, dict):
                continue
            for first, owners in answer.items():
                if isinstance(owners, list):  # its tmux sessions, never a Remote Control one: "<node>~<id>"
                    found.setdefault(str(first), []).extend(f"{name}{SEPARATOR}{o}" for o in owners)
        return found

    def names(self, session_id: str) -> list[NameSeen]:
        """A node's session's other names, as its node keeps them (an older node: none)."""
        try:
            result = self._call(session_id, "names")
        except Invalid:
            return []
        return [NameSeen(r["name"], r["source"], datetime.fromisoformat(r["last_seen"])) for r in result or []]

    def conversation(self, session_id: str, after: int, limit: int, around: int | None = None) -> Conversation:
        params: dict[str, Any] = {"after": after, "limit": limit, "thinking": True}  # an older node reads it not
        if around is not None:  # an older node reads it as `after`: from about there on
            params.update(around=around, after=around - 1)
        said = Conversation.model_validate(self._call(session_id, "conversation", params))
        news = ConversationNews(said.items)  # told among the items, set apart again
        return said.model_copy(update={"session_id": session_id, "items": news.items, "thoughts": news.thoughts})

    def thinking(self, session_id: str, seq: int, thought: str) -> Thinking:
        node, _ = self._require(session_id)
        if not supports(self.nodes.link_of(node.record.name).protocol_version, "thinking"):
            raise Conflict(f"{node.record.name} cannot do this yet: update muxtower there")
        return Thinking.model_validate(self._call(session_id, "thinking", {"seq": seq, "thought": thought}))

    def image(self, session_id: str, path: str) -> ImageFile:
        return typed(base64.b64decode(self._call(session_id, "image", {"path": path})["data"]))

    def screen(self, session_id: str, history: int) -> Screen:
        result = self._call(session_id, "screen", {"history": history})
        return Screen.model_validate(result).model_copy(update={"session_id": session_id})

    def approve(
        self, session_id: str, option: str | None, answers: list[list[str]] | None = None, expected: str | None = None,
        typed: list[str | None] | None = None,
    ) -> tuple[AgentState, str]:  # fmt: skip
        """`expected` goes to its node, which answers only that request (before 0.1.425, only a question's)."""
        return self._approve(session_id, option, answers, expected, typed, restricted=False)

    def restricted_approve(
        self,
        session_id: str,
        option: str | None,
        answers: list[list[str]] | None,
        expected: str | None,
        typed: list[str | None] | None,
    ) -> tuple[AgentState, str]:
        return self._approve(session_id, option, answers, expected, typed, restricted=True)

    def _approve(
        self,
        session_id: str,
        option: str | None,
        answers: list[list[str]] | None,
        expected: str | None,
        typed: list[str | None] | None,
        *,
        restricted: bool,
    ) -> tuple[AgentState, str]:
        params: dict[str, object] = {"option": option}
        if not restricted:
            params["owner"] = True
        if answers is not None:
            params["answers"] = answers
        if expected is not None:
            params["expected"] = expected
        if typed is not None:  # only where the node said `free_text`: one before it would drop these words
            params["typed"] = typed
        method = "restricted_approve" if restricted else "approve"
        result = self._answered(session_id, method, params)
        return result.state, result.option or ""

    def deny(self, session_id: str, expected: str | None = None, *, by_owner: bool = False) -> AgentState:
        params: dict[str, Any] = {"owner": True} if by_owner else {}
        if expected is not None:
            params["expected"] = expected
        return self._answered(session_id, "deny", params or None).state

    def _answered(self, session_id: str, method: str, params: dict[str, Any] | None) -> ApprovalResult:
        try:
            return ApprovalResult.model_validate(self._call(session_id, method, params))
        except Conflict as exc:
            named = params is not None and "expected" in params
            if named and exc.response.code is None and str(exc).startswith(NOT_WAITING):
                raise RequestChanged() from exc  # in an older node's words
            raise

    def send_input(
        self, session_id: str, body: SendInput, sender: Sender = Sender.OWNER, *, restricted: bool = False
    ) -> None:
        """`sender`: whose words they are, beside the request, never in it: no client says that of its own. A node older
        than the field ignores it, and types them as the owner's."""
        node, _ = self._require(session_id)
        _takes_length(self.nodes.link_of(node.record.name), body)
        params: dict[str, Any] = {"body": body.model_dump(mode="json"), "sender": sender.value}
        if not restricted and sender is Sender.OWNER:
            params["owner"] = True
        self._call(session_id, "restricted_input" if restricted else "input", params)

    def interrupt(self, session_id: str) -> AgentState:
        """Its turn stopped by its node (protocol 6)."""
        node, session = self._require(session_id)
        link = self.nodes.link_of(node.record.name)
        if not supports(link.protocol_version, "interrupt"):
            # Compat for a node below protocol 6: Escape as a key while it works, as the app sent before. Goes
            # when nodes/protocol.py OLDEST reaches 6.
            if session.state == AgentState.BUSY:
                self.send_input(session_id, SendInput(key="Escape"))
            return session.state
        return InterruptResult.model_validate(self._call(session_id, "interrupt")).state

    def box_state(self, session_id: str) -> BoxState:
        """What its agent's input box holds, read on its node (protocol 11). An older node cannot say: 409, never a
        guess, as what asks would interrupt it."""
        node, _ = self._require(session_id)
        if not supports(self.nodes.link_of(node.record.name).protocol_version, "box_state"):
            raise Conflict(f"{node.record.name} runs an older muxtower, which cannot say what its input box holds: "
                           "update it, or wait until it is idle")  # fmt: skip
        said = self._call(session_id, "box_state")
        try:
            return BoxState(said["state"])
        except (KeyError, TypeError, ValueError):  # a newer node's word for it
            return BoxState.NOT_KNOWN

    def fresh_start(self, session_id: str, message: str, check_only: bool, box_unseen_ok: bool = False) -> str:
        """Started fresh on its node, which keeps it under way and sends the handover (protocol 8); an older node
        offers none (`Capabilities.fresh_start` false there): 409."""
        node, _ = self._require(session_id)
        if not supports(self.nodes.link_of(node.record.name).protocol_version, "fresh_start"):
            raise Conflict(f"{node.record.name} runs an older muxtower: it cannot start a session fresh")
        params: dict[str, Any] = {"message": message, "check_only": check_only}
        if box_unseen_ok:  # a node older than it does not ask: it never refused for that
            params["box_unseen_ok"] = True
        said = self._call(session_id, "fresh_start", params)
        return FreshStartMessage.model_validate(said).message

    def resume_after_limit(
        self, session_id: str, since: datetime, *, check_only: bool, though_running: bool = False
    ) -> Resumed:
        """Looked at, or typed, by its node (protocol 17); an older one is asked nothing: 409."""
        params = {"since": since.isoformat(), "check_only": check_only, "though_running": though_running}
        timeout = CALL_SECONDS if check_only else RESUME_SECONDS
        return Resumed.read(self._call(session_id, "resume_after_limit", params, timeout), check_only)

    def session_usage(self, session_id: str, zone: str | None) -> SessionUsage:
        """Its token usage, read on its node (protocol 7); a node older than that reads none (404)."""
        node, _ = self._require(session_id)
        if not supports(self.nodes.link_of(node.record.name).protocol_version, "session_usage"):
            raise NotFound(f"{node.record.name} runs an older muxtower: it reads no token usage")
        params = {"zone": zone} if zone else None
        return SessionUsage.model_validate(self._call(session_id, "session_usage", params))

    def owner_wrote(self, session_id: str) -> None:
        node, session = self._require(session_id)
        link = self.nodes.link_of(node.record.name)
        self._call_link(link, "owner_wrote", {"session_id": session.id}, WROTE_SECONDS)

    def owner_input(self, session_id: str, body: SendInput) -> bool | None:
        node, session = self._require(session_id)
        link = self.nodes.link_of(node.record.name)
        if not supports(link.protocol_version, "owner_input"):
            return None
        return (
            self._call_link(
                link,
                "owner_input",
                {
                    "session_id": session.id,
                    "body": body.model_dump(mode="json"),
                },
                CALL_SECONDS,
            )
            is True
        )

    def send_if_no_dialog(self, session_id: str, body: SendInput, key: str | None = None) -> bool | None:
        """`key`: kept there (`SessionDirectory.send_if_no_dialog`); an older node does not read it, and types again."""
        node, session = self._require(session_id)
        link = self.nodes.link_of(node.record.name)
        if not supports(link.protocol_version, "send_if_no_dialog"):
            return None
        _takes_length(link, body)
        params = {"session_id": session.id, "body": body.model_dump(mode="json")}
        if key is not None:
            params["key"] = key
        said = self._call_link(link, "send_if_no_dialog", params, CALL_SECONDS)
        if said == MAYBE_TYPED:
            raise MaybeTyped
        return said is True

    def resolve_held_input(self, session_id: str, input_id: str, *, type_now: bool, box_unseen_ok: bool) -> None:
        node, session = self._require(session_id)
        link = self.nodes.link_of(node.record.name)
        if not supports(link.protocol_version, "resolve_held_input"):
            raise NotFound("that held message is no longer waiting")
        params = {"session_id": session.id, "input_id": input_id, "type_now": type_now}
        if box_unseen_ok:
            params["box_unseen_ok"] = True
        self._call_link(link, "resolve_held_input", params, CALL_SECONDS)

    def side_chat(self, session_id: str, params: dict[str, Any]) -> Any:
        return self._call(session_id, "side_chat", params, timeout=135.0)

    def upload_step(self, session_id: str, params: dict[str, Any]) -> Any:
        """One step of a file's upload to its node (`attachments.py`)."""
        return self._call(session_id, "attachment", params)

    def media_step(self, session_id: str, params: dict[str, Any]) -> Any:
        """An image or a video its session's conversation shows there (`sessions/media_reading.py`)."""
        return self._call(session_id, "media", params)

    def linked_file_step(self, session_id: str, params: dict[str, Any]) -> Any:
        """A file its session's agent linked in a reply (`sessions/linked_reading.py`)."""
        return self._call(session_id, "linked_file", params)

    def shared_step(self, session_id: str, params: dict[str, Any]) -> Any:
        """A file its session shared there (`shared/`): `stat`, or `read` one piece."""
        return self._call(session_id, "shared", params)

    def accept_suggestion(self, session_id: str, text: str) -> None:
        self._call(session_id, "accept_suggestion", {"text": text})

    def send_now(self, session_id: str) -> None:
        self._call(session_id, "send_now")

    def send_held_input(
        self, session_id: str, input_id: str, box_unseen_ok: bool = False, skip_question: str | None = None
    ) -> None:
        """Sent by its node, which holds it (protocol 10). An older node is asked nothing: what it knows would type
        the message into a dialog, or cancel it."""
        node, _ = self._require(session_id)
        if not supports(self.nodes.link_of(node.record.name).protocol_version, "send_held_input"):
            raise Conflict(f"{node.record.name} cannot do this yet: update muxtower there")
        params: dict[str, Any] = {"input_id": input_id, **({"box_unseen_ok": True} if box_unseen_ok else {})}
        if skip_question is not None:
            params["skip_question"] = skip_question
        self._call(session_id, "send_held_input", params)

    def resolve_unsent(self, session_id: str, unsent_id: str, *, send: bool) -> None:
        self._call(session_id, "resolve_unsent", {"unsent_id": unsent_id, "send": send})

    def send_text(self, session_id: str, text: str, images: list[ImageInput] | None = None) -> None:
        self.send_input(session_id, SendInput(text=text, enter=True, images=images or []))

    def send_key(self, session_id: str, key: str) -> None:
        self.send_input(session_id, SendInput(key=key))

    def resize(self, session_id: str, body: Resize) -> None:
        self._call(session_id, "resize", {"body": body.model_dump(mode="json")})

    def release_size(self, session_id: str) -> None:
        self._call(session_id, "release_size")

    def recover(self, session_id: str) -> Session:
        """Starts again, on its node, a session a restart interrupted there (`recovery/`)."""
        node, _ = self._require(session_id)
        result = self._call(session_id, "recover", timeout=CREATE_SECONDS)
        if result is None:
            raise Conflict(f"{session_id} is not interrupted")
        return self.view(node, Session.model_validate(result))

    def online(self, name: str) -> bool:
        node = self.nodes.all().get(name)
        return bool(node and node.online)

    def resume_archived(self, name: str, session_id: str, cwd: str | None) -> Session:
        """Starts again, on node `name`, a session archived there (its id there), its conversation resumed."""
        try:
            result = self.call(name, "resume_archived", {"session_id": session_id, "cwd": cwd}, CREATE_SECONDS)
        except Invalid as exc:
            raise Conflict(f"{name} cannot do this yet: update muxtower there ({exc})") from exc
        started = Session.model_validate(result)
        node = self.nodes.node(name)
        # Listed as it runs now, before its node's next report: until then the hub holds it archived, and a
        # task queued to it (its prompt, `mcp/session_tools.py`) would be found so and not delivered.
        self.nodes.remember(node, started)
        return self.view(node, started)

    def claude_conversation(
        self, name: str, remote_id: str | None, agent_id: str | None, cwd: str | None = None
    ) -> Place:
        """A Remote Control session's conversation as node `name` sees it (`continuing/place.py`), and whether
        its resume would start there (`Place.checked`; a node too old to check ignores `cwd` and says nothing,
        so it reads as unchecked: an addition, no new method). Invalid: a node too old to say."""
        params = {"remote_id": remote_id, "agent_id": agent_id, "cwd": cwd}
        found = self.call(name, "claude_conversation", params)
        return Place.of(found)

    def update(self, session_id: str, patch: UpdateSession) -> Session:
        node, _ = self._require(session_id)
        result = Session.model_validate(self._call(session_id, "update", {"patch": patch.model_dump(mode="json")}))
        return self.view(node, result)

    def terminate(self, session_id: str) -> None:
        self._call(session_id, "terminate")

    def archive(self, session_id: str) -> HeldNotSent | None:
        return _not_sent(session_id, self._call(session_id, "archive", timeout=CREATE_SECONDS))

    def archive_for_agent(self, session_id: str) -> HeldNotSent | None:
        """The node looks at the process itself; one too old to know `by_agent` has no such session to refuse."""
        return _not_sent(session_id, self._call(session_id, "archive", {"by_agent": True}, timeout=CREATE_SECONDS))

    def mark_read(self, session_id: str) -> None:
        """Best effort: read here already (the marks), and on its node when it is connected."""
        node, _ = self._require(session_id)
        if node.online:
            self._call(session_id, "mark_read")

    def detect_folder(self, session_id: str) -> str | None:
        folder = self._call(session_id, "detect_folder", timeout=CREATE_SECONDS)
        return folder if isinstance(folder, str) else None

    def _check_images(self, name: str, request: CreateSession, body: dict[str, Any]) -> None:
        """Before anything is asked of it: that the node takes a first message with pictures, and that they fit the
        link's frame (a larger one closes the link)."""
        told = (RuntimeInfo.model_validate(r) for r in self.nodes.node(name).record.runtimes)
        info = next((r for r in told if r.name == request.runtime), None)
        if info is None or not (info.first_images_headless if request.headless else info.first_images):
            raise Conflict(f"{name} takes no pictures with a first message for {request.runtime}")
        if len(json.dumps(body)) > MAX_FRAME_BYTES - FRAME_ROOM:
            raise TooLarge(f"the pictures are too large together to send to {name}: attach fewer or smaller ones")

    def create(
        self,
        name: str,
        request: CreateSession,
        *,
        continuation_source: str | None = None,
        remember_prefs: bool = False,
    ) -> Session:
        link = self.nodes.link_of(name)
        if (request.model or request.effort) and not link.launch_prefs:
            raise NodeOutdated(name, "a model or effort picked here (or start it with the agent's default)")
        if request.create_cwd and not link.create_cwd:
            raise NodeOutdated(name, "creating a missing folder (or start it in a folder that is there)")
        excluded = {field for field in ("account_id", "resume", "model", "effort") if getattr(request, field) is None}
        if not link.launch_prefs:
            excluded.update({"model", "effort"})
        if not request.images:
            excluded.add("images")  # a node that does not know the field refuses the whole request
        if not request.create_cwd:
            excluded.add("create_cwd")  # as above
        excluded.add("terminal_server")  # never a node's; as above
        body = request.model_copy(update={"node": None}).model_dump(mode="json", exclude=excluded)
        if request.images:
            self._check_images(name, request, body)
        params: dict[str, Any] = {"request": body}
        if remember_prefs and link.launch_prefs:
            params["remember_prefs"] = True
        if continuation_source:
            if link.accounts is not None:
                params["continuation_source"] = continuation_source
            raw = self._call_link(link, "create", params, CREATE_SECONDS)
        elif request.account_id is None and request.resume is None:
            raw = self._call_link(link, "create", params, CREATE_SECONDS)
        else:
            if request.account_id is None and request.resume is not None and link.accounts is None:
                flags = self.resume_flags(request.runtime)
                if not flags:
                    raise Invalid(f"{request.runtime} sessions cannot be resumed from here")
                body.pop("resume")
                body["args"] = [*request.args, *flags, request.resume]
            elif link.accounts is None or (
                request.account_id is not None
                and not any(item.id == request.account_id and item.runtime == request.runtime for item in link.accounts)
            ):
                choices = ", ".join(item.id for item in link.accounts or [] if item.runtime == request.runtime)
                raise Conflict(
                    f"{name} did not advertise account {request.account_id} for {request.runtime}. "
                    f"Available IDs: {choices or 'none'}.",
                    code=ConflictCode.ACCOUNT_UNAVAILABLE,
                )
            raw = self._call_link(link, "create", params, CREATE_SECONDS)
        result = Session.model_validate(raw)
        node = self.nodes.node(name)
        self.nodes.remember(node, result)
        if remember_prefs:
            remember_pick(
                partial(self.nodes.remember_launch_prefs, name), result.runtime, request.model, request.effort
            )
        return self.view(node, result)

    # --- screens (from the stream, on the event loop: never waits) ----------------------------

    def watch_screen(self, session_id: str, history: int, watching: bool) -> None:
        found = self._resolve(session_id)
        if found is None:
            return
        node, session = found
        self.nodes.watch(node, session.id, history, watching)
        link, loop = node.link, self.nodes.loop
        if link is not None and loop is not None:
            method = "watch_screen" if watching else "unwatch_screen"
            params = {"session_id": session.id, "history": history}
            asyncio.run_coroutine_threadsafe(link.notify(method, params), loop)
