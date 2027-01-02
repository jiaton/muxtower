"""The session directory of a daemon with nodes: a node's sessions are one more source, and what a
source cannot do (a screen, input as typed, resizing, renaming, stopping) goes to the node as well.

Every daemon is built with it; one that no node has joined behaves exactly as `SessionDirectory`."""

import logging
import threading
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from datetime import datetime
from typing import Any, TypeVar

from muxtower.attachments.ports import Upload
from muxtower.errors import Conflict, Unavailable
from muxtower.nodes.attachments import NodeUpload
from muxtower.nodes.labels import MachineLabels
from muxtower.nodes.linked_file import node_read as linked_read
from muxtower.nodes.linked_file import node_stat as linked_stat
from muxtower.nodes.media import ArchivedFiles, NodeFiles
from muxtower.nodes.media import node_read as media_read
from muxtower.nodes.media import node_stat as media_stat
from muxtower.nodes.processes import NodeProcesses
from muxtower.nodes.shared import node_read, node_stat
from muxtower.nodes.source import NodeSource
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.shown import shown_is_dialog
from muxtower.sessions.directory import SessionDirectory, Shown, at_prompt
from muxtower.sessions.images import ImageFile
from muxtower.sessions.limit_resume import Resumed
from muxtower.sessions.linked_files import BUSY, LinkAsk, LinkedFile
from muxtower.sessions.media import MediaInfo
from muxtower.sessions.media_reading import MediaAsk
from muxtower.sessions.models import Conversation, Session, UpdateSession
from muxtower.sessions.names import NameSeen
from muxtower.sessions.ports import SessionSourcePort
from muxtower.sessions.skipping import OTHER_PROMPT
from muxtower.sessions.thoughts import Thinking
from muxtower.sessions.titles import Titles
from muxtower.shared.models import SharedFile
from muxtower.terminal.models import Resize, Screen, Sender, SendInput

T = TypeVar("T")


logger = logging.getLogger("muxtower.nodes")


class HubDirectory(SessionDirectory):
    def __init__(self, *args: Any, nodes: NodeSource, node_processes: NodeProcesses, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.nodes = nodes
        self.node_processes = node_processes
        self.labels: MachineLabels | None = None  # the owner's machine labels, shown in place of names
        self.titles: Titles | None = None  # a rename on Claude's side too (`sessions/titles.py`)
        # Set by the app (`sessions/resume_rounds.py`): around a message of the owner's that goes in, and around the
        # drop of one that is held.
        self.way_for: Callable[[str], AbstractContextManager[Callable[[], None]]] = lambda _: nullcontext(lambda: None)
        self.dropping: Callable[[str, str], AbstractContextManager[None]] = lambda *_: nullcontext()
        self.sources = [nodes, *self.sources]  # asked first: it yields what it does not run (`owns`)
        nodes.elsewhere = lambda session_id: any(s is not nodes and s.owns(session_id) for s in self.sources)

    def _decorate(self, session: Session) -> Session:
        """Also: a session no daemon runs, in a folder of the one node of its kind, is taken for that
        node's; a machine the owner named as a node is spelled as the node is."""
        session = super()._decorate(session)
        machine = session.machine
        if machine is None and session.node is None and not session.on_host:
            machine = self.node_processes.machine_for(session.cwd)
        return self._on_machine(session, self._shown_machine(machine, session.machine_label))

    def _shown_machine(self, machine: str | None, label: str | None) -> Shown:
        if machine:
            machine = self.node_processes.named(machine) or machine
        return machine, self.labels.label(machine) if self.labels is not None else None

    def _on_node(self, session_id: str) -> bool:
        """Its node has it, and it is not one kept in the archive here."""
        archived = self.archive_store is not None and self.archive_store.get(session_id) is not None
        return not archived and self.source_of(session_id) is self.nodes

    def names(self, session_id: str) -> Sequence[NameSeen]:
        if self._on_node(session_id):  # kept where it runs
            return self.nodes.names(session_id)
        return super().names(session_id)

    def conversation(self, session_id: str, after: int, limit: int, around: int | None = None) -> Conversation:
        if self._on_node(session_id):  # its node reads it from where it is whole (its transcript)
            self.require(session_id, "conversation")
            return self.nodes.conversation(session_id, after, limit, around)
        return super().conversation(session_id, after, limit, around)

    def thinking(self, session_id: str, seq: int, thought: str) -> Thinking:
        if self._on_node(session_id):
            self.require(session_id, "conversation")
            return self.nodes.thinking(session_id, seq, thought)
        return super().thinking(session_id, seq, thought)

    def image(self, session_id: str, path: str) -> ImageFile:
        session, files = self._files_of(session_id)
        if files is None:
            return super().image(session_id, path)
        self.require(session.id, "conversation")
        return self._reach_node(session.id, lambda: files.image(session.id, path))

    def screen(self, session_id: str, history: int) -> Screen:
        if self._on_node(session_id):
            self.require(session_id, "screen")
            return self.nodes.screen(session_id, history)
        return super().screen(session_id, history)

    def watch_screen(self, session_id: str, history: int, watching: bool) -> None:
        if self.nodes.owns(session_id):
            self.nodes.watch_screen(session_id, history, watching)
        else:
            super().watch_screen(session_id, history, watching)

    def send_input(
        self, session_id: str, body: SendInput, *, fresh_start: bool = False, sender: Sender = Sender.OWNER,
        into_dialog: bool = False, restricted: bool = False,
    ) -> None:  # fmt: skip
        if not self._on_node(session_id):
            return super().send_input(
                session_id, body, fresh_start=fresh_start, sender=sender, into_dialog=into_dialog, restricted=restricted
            )
        session = self.get(session_id)
        keys = session.capabilities.keys
        if session.offline or session.archived_at:
            raise Conflict(f"{session.node} is offline" if session.offline else "this session is archived")
        if body.key is not None and keys and body.key not in keys:
            raise Conflict(f"this session takes only these keys: {', '.join(keys)}")
        self.nodes.send_input(session_id, body, sender, restricted=restricted)

    def owner_wrote(self, session_id: str) -> None:
        """Kept by its machine's own clock, and nobody waits for that. An older node cannot take it, and one that is
        offline now is not told later: there it does not count."""
        if self._on_node(session_id):
            threading.Thread(target=self._tell_wrote, args=(session_id,), daemon=True).start()
        else:
            super().owner_wrote(session_id)

    def _tell_wrote(self, session_id: str) -> None:
        try:
            self.nodes.owner_wrote(session_id)
        except Exception as exc:  # noqa: BLE001 - what they sent goes in all the same
            logger.info("%s was not told that the owner wrote: %s", session_id, exc)

    def _source_denies(
        self, source: SessionSourcePort, session_id: str, expected: str | None, by_owner: bool
    ) -> AgentState:
        if source is self.nodes:
            return self.nodes.deny(session_id, expected, by_owner=by_owner)
        return super()._source_denies(source, session_id, expected, by_owner)

    def send_or_hold(self, session_id: str, body: SendInput) -> bool:
        if body.text is None or not self.get(session_id).capabilities.headless:
            return self._send_or_hold(session_id, body)
        # It holds nothing and keeps no time of their words: nothing else would say that this one goes in.
        with self.way_for(self._own_id(session_id)) as was_held:
            if held := self._send_or_hold(session_id, body):
                was_held()
            return held

    def _own_id(self, session_id: str) -> str:
        """A session answers to its remote id too: what the hub keeps of it is under its own."""
        found = self.find(session_id)
        return found.id if found is not None else session_id

    def _send_or_hold(self, session_id: str, body: SendInput) -> bool:
        if not self._on_node(session_id):
            return super().send_or_hold(session_id, body)
        result = self.nodes.owner_input(session_id, body)
        if result is not None:
            return result
        # An older node can still take ordinary input, but cannot safely hold text across dialogs.
        if body.text is not None:
            session = self.get(session_id)
            if body.dialog_rule is not None or self._at_prompt(session):
                raise Conflict("update the node to send text while it shows a dialog")
            runtime = self._dialog_runtime(session)
            if runtime and runtime.config.hold_dialog_input:
                if shown_is_dialog(runtime.classify(self.nodes.screen(session_id, 0).text)):
                    raise Conflict("update the node to send text while it shows a dialog")
        self.send_input(session_id, body)
        return False

    def sent_after(self, session_id: str, mark: int) -> bool | None:
        if self._on_node(session_id):
            return None  # its node checks what it types: not known here
        return super().sent_after(session_id, mark)

    def send_if_no_dialog(self, session_id: str, body: SendInput, *, key: str | None = None) -> bool:
        if not self._on_node(session_id):
            return super().send_if_no_dialog(session_id, body, key=key)
        sent = self.nodes.send_if_no_dialog(session_id, body, key)
        if sent is not None:
            return sent
        # Older nodes accept plain input; use the state they last reported.
        session = self.get(session_id)
        if session.needs_attention or (self._dialog_runtime(session) and at_prompt(session)):
            return False
        self.send_input(session_id, body, sender=Sender.TEAM)
        return True

    def resume_after_limit(
        self, session_id: str, since: datetime, *, check_only: bool, though_running: bool = False
    ) -> Resumed:
        if self._on_node(session_id):
            return self.nodes.resume_after_limit(
                session_id, since, check_only=check_only, though_running=though_running
            )
        return super().resume_after_limit(session_id, since, check_only=check_only, though_running=though_running)

    def resolve_held(self, session_id: str, input_id: str, *, type_now: bool, box_unseen_ok: bool = False) -> None:
        own = self._own_id(session_id)
        with self.way_for(own) if type_now else self.dropping(own, input_id):
            self._resolve_held(session_id, input_id, type_now, box_unseen_ok)

    def _resolve_held(self, session_id: str, input_id: str, type_now: bool, box_unseen_ok: bool) -> None:
        if self._on_node(session_id):
            self.nodes.resolve_held_input(session_id, input_id, type_now=type_now, box_unseen_ok=box_unseen_ok)
        else:
            super().resolve_held(session_id, input_id, type_now=type_now, box_unseen_ok=box_unseen_ok)

    def box_state(self, session_id: str) -> BoxState:
        return self.nodes.box_state(session_id) if self._on_node(session_id) else super().box_state(session_id)

    def send_held(
        self, session_id: str, input_id: str, *, box_unseen_ok: bool = False, skip_question: str | None = None
    ) -> None:
        with self.way_for(self._own_id(session_id)):
            self._send_held_input(session_id, input_id, box_unseen_ok, skip_question)

    def _send_held_input(self, session_id: str, input_id: str, box_unseen_ok: bool, skip_question: str | None) -> None:
        if not self._on_node(session_id):
            super().send_held(session_id, input_id, box_unseen_ok=box_unseen_ok, skip_question=skip_question)
            return
        if skip_question is not None:
            pending = self.get(session_id).pending
            if pending is None or not pending.can_skip:  # nor does an older node, which never says so, know the word
                raise Conflict(OTHER_PROMPT)
        self.nodes.send_held_input(session_id, input_id, box_unseen_ok, skip_question)

    def upload(self, session_id: str, name: str, media_type: str) -> Upload:
        if not self._on_node(session_id):
            return super().upload(session_id, name, media_type)
        session = self.get(session_id)
        if session.offline or session.archived_at:
            raise Conflict(f"{session.node} is offline" if session.offline else "this session is archived")
        return NodeUpload(self.nodes, session_id, name, media_type)  # saved there, by its node's rules

    def shared_file(self, session_id: str, file_id: str) -> SharedFile:
        if not self._on_node(session_id):
            return super().shared_file(session_id, file_id)
        return self._reach_node(session_id, lambda: node_stat(self.nodes, session_id, file_id))

    def read_shared(self, session_id: str, file_id: str, offset: int, length: int) -> bytes:
        if not self._on_node(session_id):
            return super().read_shared(session_id, file_id, offset, length)
        return self._reach_node(session_id, lambda: node_read(self.nodes, session_id, file_id, offset, length))

    def media_info(self, session_id: str, ask: MediaAsk) -> MediaInfo:
        session_id, files = self._media_from(session_id, ask)
        if files is None:
            return super().media_info(session_id, ask)
        return self._reach_node(session_id, lambda: media_stat(files, session_id, ask))

    def read_media(self, session_id: str, ask: MediaAsk, offset: int, length: int) -> bytes:
        session_id, files = self._media_from(session_id, ask)
        if files is None:
            return super().read_media(session_id, ask, offset, length)
        return self._reach_node(session_id, lambda: media_read(files, session_id, ask, offset, length))

    def _files_of(self, session_id: str) -> tuple[Session, NodeFiles | None]:
        """The session, and the node its files are read from: its own, archived here or not. None: not a node's."""
        session = self.get(session_id)
        if session.node is None:
            return session, None
        return session, ArchivedFiles(self.nodes, session.node) if session.archived_at else self.nodes

    def _media_from(self, session_id: str, ask: MediaAsk) -> tuple[str, NodeFiles | None]:
        """Whom to ask, and by which id. An image inside a tool's result comes from where its conversation is read."""
        if ask.path is None:
            return session_id, self.nodes if self._on_node(session_id) else None
        session, files = self._files_of(session_id)
        return session.id, files

    def linked_file(self, session_id: str, ask: LinkAsk) -> LinkedFile:
        sid = self.get(session_id).id  # first: a Remote Control id can stand for a node's session, or for one here
        if not self._on_node(sid):
            return super().linked_file(sid, ask)
        return self._reach_node(sid, lambda: linked_stat(lambda p: self.nodes.linked_file_step(sid, p), ask))

    def read_linked(self, session_id: str, ask: LinkAsk, tag: str, offset: int, length: int) -> bytes:
        sid = self.get(session_id).id
        if not self._on_node(sid):
            return super().read_linked(sid, ask, tag, offset, length)
        step = lambda p: self.nodes.linked_file_step(sid, p)  # noqa: E731
        return self._reach_node(sid, lambda: linked_read(step, ask, tag, offset, length))

    def _reach_node(self, session_id: str, ask: Callable[[], T]) -> T:
        """Asked of its node; Conflict when the node cannot be reached now (offline, or its link fails)."""
        session = self.get(session_id)
        if session.offline:
            raise Conflict(f"{session.node} is offline")
        try:
            return ask()
        except Unavailable as exc:
            if str(exc) == BUSY:  # it was reached, and says to try again
                raise
            raise Conflict(f"{session.node} cannot be reached now: {exc}") from exc

    def resize(self, session_id: str, body: Resize) -> None:
        if self._on_node(session_id):
            self.require(session_id, "resize")
            self.nodes.resize(session_id, body)
        else:
            super().resize(session_id, body)

    def release_size(self, session_id: str) -> None:
        if not self._on_node(session_id):
            super().release_size(session_id)
        elif self.get(session_id).capabilities.resize:
            self.nodes.release_size(session_id)

    def update(self, session_id: str, patch: UpdateSession) -> Session:
        if self._on_node(session_id):
            updated = self._decorate(self.nodes.update(session_id, patch))
        else:
            updated = super().update(session_id, patch)
        if patch.name is not None and self.titles is not None:  # its name on Claude's side too
            self.titles.renamed(self.find(session_id) or updated, patch.name)
        return updated

    def terminate(self, session_id: str) -> None:
        if self._on_node(session_id) and not (self.archive_store and self.archive_store.get(session_id)):
            self.require(session_id, "terminate")
            self.nodes.terminate(session_id)
        else:
            super().terminate(session_id)
