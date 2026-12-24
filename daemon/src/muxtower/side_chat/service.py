"""Side questions stay on the machine and in the login that own the thread."""

import re
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from muxtower.agents.home import AgentHome
from muxtower.errors import Conflict, Invalid, NotFound
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.models import Session
from muxtower.sessions.ports import LiveConversations
from muxtower.sessions.transcript_formats import agent_id_of
from muxtower.side_chat.adapters import ADAPTERS, Parent
from muxtower.side_chat.context import INSTRUCTIONS, build_payload, format_session_context
from muxtower.side_chat.identity import side_key
from muxtower.side_chat.models import AskSideChat, SideChatMessage, SideChatReply, SideChatRole, SideChatThread
from muxtower.side_chat.ports import SideChatRunner, SideChatStore
from muxtower.side_chat.settings import Unreadable, names_provider

MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@\[\]-]{0,199}")  # one that can be named to a CLI


def _require(session: Session, thread: str) -> None:
    if (
        not thread
        or session.capabilities.side_chat != thread
        or session.offline
        or session.archived_at
        or session.interrupted_at
        or session.fresh_start
    ):
        raise Conflict("Side chat is not available for this thread.")


class SideChatService:
    def __init__(
        self,
        directory: SessionDirectory,
        store: SideChatStore,
        runner: SideChatRunner,
        remote: Callable[[str, dict[str, Any]], Any],
    ) -> None:
        self.directory = directory
        self.store = store
        self.runner = runner
        self.remote = remote
        self._lock = threading.Lock()
        self._in_flight: dict[str, tuple[str, AskSideChat]] = {}

    def _dispatch(self, sid: str, thread: str, action: str, body: AskSideChat | None = None) -> dict[str, Any]:
        session = self.directory.get(sid)
        _require(session, thread)
        params: dict[str, Any] = {
            "thread": thread,
            "action": action,
            "body": body.model_dump(mode="json") if body else None,
        }
        if session.node:
            return dict(self.remote(sid, params))
        return self.local(sid, params)

    def thread(self, session_id: str, thread: str) -> SideChatThread:
        return SideChatThread.model_validate(self._dispatch(session_id, thread, "read")).model_copy(
            update={"session_id": session_id}
        )

    def clear(self, session_id: str, thread: str) -> None:
        self._dispatch(session_id, thread, "clear")

    def ask(self, session_id: str, thread: str, body: AskSideChat) -> SideChatReply:
        return SideChatReply.model_validate(self._dispatch(session_id, thread, "ask", body))

    def _current(self, sid: str, thread: str) -> Session:
        session = self.directory.local.get(sid)
        _require(session, thread)
        if session.id != sid or session.node or side_key(self.directory.local.record(sid)) != thread:
            raise Conflict("Side chat thread changed.")
        return session

    def local(self, sid: str, params: dict[str, Any]) -> dict[str, Any]:
        thread = str(params.get("thread", ""))
        with self._lock:
            session = self._current(sid, thread)
            current = self._in_flight.get(sid)
            if params.get("action") == "read":
                pending = current[1] if current and current[0] == thread else None
                return SideChatThread(
                    session_id=sid, messages=self.store.list(sid, thread), pending=pending
                ).model_dump(mode="json")
            if current:
                raise Conflict("Side chat is already answering a question.")
            if params.get("action") == "clear":
                self.store.clear(sid)
                return {}
            if params.get("action") != "ask":
                raise Invalid("Unknown side chat action.")
            try:
                body = AskSideChat.model_validate(params.get("body"))
            except ValidationError:
                raise Invalid("Invalid side question.") from None
            if not body.question.strip():
                raise Invalid("Question cannot be empty.")
            if len(self._in_flight) >= 4:
                raise Conflict("Too many side questions in progress.")
            self._in_flight[sid] = (thread, body)
        try:
            answer = self._answer(session, thread, body)
            pair = (
                SideChatMessage(
                    id=uuid4().hex,
                    role=SideChatRole.USER,
                    content=body.question,
                    quote=body.quote,
                    created_at=datetime.now(UTC),
                ),
                SideChatMessage(
                    id=uuid4().hex, role=SideChatRole.ASSISTANT, content=answer, created_at=datetime.now(UTC)
                ),
            )
            with self._lock:
                self._current(sid, thread)
                self.store.append(sid, thread, pair)
                return SideChatReply(
                    user_message=pair[0], assistant_message=pair[1], messages=self.store.list(sid, thread)
                ).model_dump(mode="json")
        finally:
            with self._lock:
                del self._in_flight[sid]

    def _is_conversation(self, session: Session, home: AgentHome, agent_id: str | None) -> bool:
        """Whether the pane's remote session, where it has one, is this conversation: the same id, or, for a Remote
        Control bridge, what the live process that holds it says it has. Unknown is no."""
        if not session.remote_id or session.remote_id == agent_id:
            return True
        readers = self.directory.local.account_readers
        reader = readers.processes(home) if readers else None
        return isinstance(reader, LiveConversations) and reader.running_conversation(session.remote_id) == agent_id

    def _model(self, sid: str) -> str | None:
        """The model of the session's last response, where its usage is read."""
        try:
            model = self.directory.token_usage(sid, None).model
        except NotFound:
            return None
        return model if model and MODEL.fullmatch(model) else None

    def _answer(self, session: Session, thread: str, body: AskSideChat) -> str:
        local = self.directory.local
        sid = session.id
        record = local.record(sid)
        runtime = local.runtime_of(record)
        accounts = local.accounts
        adapter = ADAPTERS.get(runtime.config.side_fork) if runtime else None
        if not runtime or not adapter or not accounts or side_key(record) != thread:
            raise Conflict("Side chat is unavailable.")
        config = runtime.config
        if not record.account and any(accounts.env.get(k) for k in config.auth_overrides):
            raise Conflict("Side chat needs a CLI login without environment credentials.")
        address = {name: accounts.env.get(name) for name in adapter.address_env}
        # A tmux server started elsewhere, or before this daemon, may give its sessions an address this daemon has not.
        if any(address.values()) or (address and not local.tmux.launch_env_matches(record.pane.socket, address)):
            raise Conflict("Side chat doesn't run through a custom API address yet.")
        binding = accounts.resolve(config, session.account_id, record.account)
        home = accounts.home_for(config, binding)
        if home is None or str(home.root) != record.launch_home:
            raise Conflict("Side chat login changed.")
        accounts.check(config, binding, check_default=True)
        try:
            elsewhere = adapter.settings and names_provider(
                adapter.settings, (*adapter.address_env, *config.auth_overrides), home.root, record.cwd
            )
        except Unreadable:
            raise Conflict(
                f"Side chat can't read {config.label}'s settings, which may name a custom API address."
            ) from None
        if elsewhere:
            raise Conflict(
                f"Side chat doesn't run through a custom API address, key or provider yet: {config.label}'s settings "
                "name one."
            )
        path = local.transcript_of(sid)
        if (
            not path
            or not Path(path).is_file()
            or not home.contains(path)
            or agent_id_of(path, config.transcript) != record.agent_id
            or not self._is_conversation(session, home, record.agent_id)
        ):
            raise Conflict("The active conversation cannot be verified.")
        context = ""
        if body.excerpt:
            context = format_session_context(self.directory.conversation(sid, 0, 40).items)
            if not context:
                raise Conflict("No recent conversation excerpt is available.")
        payload = build_payload(
            session_name=session.name,
            context=context,
            history=self.store.list(sid, thread),
            question=body.question,
            quote=body.quote,
        )
        self._current(sid, thread)
        parent = str(path) if adapter.parent is Parent.TRANSCRIPT else record.agent_id
        return self.runner.ask(
            config,
            home.root,
            None if body.excerpt else parent,
            " ".join(filter(None, (INSTRUCTIONS, adapter.note))) + "\n\n" + payload,
            home_value=str(binding.root) if binding else accounts.env.get(config.account_home_env or "") or None,
            model=self._model(sid) if body.excerpt else None,
        )
