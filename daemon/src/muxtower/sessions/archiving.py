"""Archiving a session: ending it wherever it runs, then keeping it to read (`SessionArchive`), with what
starts it again (`relaunch_of`, `recovery/`)."""

import json
import logging
from collections.abc import Callable

from muxtower.errors import Conflict, NotFound
from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.endable import ends_when_archived
from muxtower.sessions.finding import LINKED, LOOKED
from muxtower.sessions.left_running import OWNER_ARCHIVES
from muxtower.sessions.models import ConversationItem, Session
from muxtower.sessions.ports import HeldNotSent, SessionRecord, SparingSource
from muxtower.sessions.transcript_formats import agent_id_of
from muxtower.terminal.ports import TERMINAL_SERVER

logger = logging.getLogger(__name__)

IN_USE = "it is in use: not archived"
ARCHIVED_ITEMS = 400  # of a conversation that has no transcript, kept when it is archived


def relaunch_of(record: SessionRecord | None, transcript: str | None, transcript_key: str | None = None) -> str | None:
    """What starts an archived session again: its options, the agent's own id (else from its transcript's
    name), how it was named, when it started. None for a session muxtower does not run here."""
    if record is None:
        return None
    return json.dumps({
        "launch_args": record.launch_args,
        "agent_id": record.agent_id or agent_id_of(transcript, transcript_key),
        "account": record.account.model_dump(mode="json") if record.account else None,
        "launch_home": record.launch_home,
        "terminal_server": record.pane.socket == TERMINAL_SERVER,
        "named": record.named,
        "named_at": record.named_at.isoformat() if record.named_at else None,
        "auto_approve": record.auto_approve,
        "created_at": record.created_at.isoformat(),
    })  # fmt: skip


class Archiver:
    def __init__(self, directory: SessionDirectory, archive: SessionArchive) -> None:
        self.directory = directory
        self.archive_store = archive
        self.archived: Callable[[str], object] | None = None  # set by the app: told each session archived here

    def archive(self, session_id: str, by_agent: bool = False, still: Callable[[], bool] | None = None) -> bool:
        """On Remote Control archived there first (if that fails, nothing has changed), then ended where
        it runs (its tmux pane closed, here or on its node), its conversation kept: the transcript it
        was read from, else the items it had. True; False for a session muxtower cannot end (Claude's
        desktop app's, `endable.py`), which is only hidden here, and not archived on Remote Control.
        The Remote Control session of a session archived already: see `_bridge`.
        `by_agent`: an agent asks. One whose agent outlived its terminal is refused then (Conflict, nothing changed):
        stopping an agent at work so is the owner's call.
        `still`: asked right before anything changes, and again under its input lock where its pane is here, whether it
        is to be archived at all; else Conflict."""
        directory = self.directory
        session = directory.get(session_id)
        if session.archived_at and session.id != session_id:
            return self._bridge(session_id)
        if not session.capabilities.archive:
            raise Conflict("archiving is not available for this session")
        if not ends_when_archived(session):
            directory.hide(session.id, True)
            return False
        own = directory.source_of(session.id)
        if by_agent and (session.terminal_closed or (own is None and directory.local.still_runs(session.id))):
            raise Conflict(OWNER_ARCHIVES)
        transcript, items = self._history(session, here=own is None)
        if still is not None and not still():
            raise Conflict(IN_USE)
        # Remote Control first; then where it runs: a source's own session (a node's, Codex's), or tmux here.
        # A node's session that also runs Remote Control is archived there too: its node has no Remote
        # Control to do it.
        # An agent's: its node first, which alone sees whether the agent outlived its terminal and may refuse.
        sparing = own if by_agent and isinstance(own, SparingSource) else None
        not_sent: HeldNotSent | None = None  # by its own node alone, which counted as it ended it
        if sparing is not None:
            not_sent = sparing.archive_for_agent(session.id)
        its_own = None if own is None or sparing is not None else session.id
        for remote_id in dict.fromkeys(filter(None, (session.remote_id, its_own))):
            if remote := directory.source_of(remote_id):
                try:
                    said = remote.archive(remote_id)
                except Exception as exc:
                    if sparing is None:
                        raise
                    # Ended on its node already: kept here all the same, its bridge left to `EndedBridges`.
                    logger.warning("session %s: ended, not archived on Remote Control: %s", session.id, exc)
                else:
                    if remote_id == its_own:
                        not_sent = said
        relaunch = None
        if own is None:
            key = directory.local.transcript_key(session.runtime)
            relaunch = relaunch_of(directory.local.repo.get(session.id), transcript, key)
            finder = directory.stored_finder
            if relaunch is not None and finder is not None and finder.kind(session.runtime) is not None:
                # Looked for now (`stored_locator`), so never again at start; and whether its pane was linked.
                relaunch = json.dumps({**json.loads(relaunch), LOOKED: True, LINKED: finder.linked(session.id)})
        # Kept first, then ended (archive = end + keep: nothing ends without its history); a pane that will
        # not close leaves it as it was, not archived.
        if own is not None:
            self.archive_store.keep(session, transcript, items, relaunch, not_sent)
        else:
            self._keep_and_close(session, transcript, items, relaunch, by_agent, still)
        if self.archived is not None:
            try:
                self.archived(session.id)
            except Exception:  # archived all the same: what follows on it is logged, never undoes it
                logger.exception("after archiving %s", session.id)
        return True

    def _history(self, session: Session, here: bool) -> tuple[str | None, list[ConversationItem] | None]:
        """What is kept of its conversation: where it is written, else its items. One whose agent muxtower no longer
        drives (interrupted, or its terminal closed) is archived without what cannot be read: its file may be long
        gone, and archiving is the only way to stop or let go of it."""
        directory = self.directory
        apart = here and (session.interrupted_at is not None or session.terminal_closed)
        transcript = directory.local.transcript_of(session.id) if here else None
        items = None
        try:
            if transcript is None and apart:
                transcript = directory.interrupted_transcript(session.id)  # by its own id
            stored = None
            if transcript is None and here:
                transcript = stored = directory.stored_locator(session.id, session.runtime)
            # Kept too beside a store's locator (archive = end + keep): the agent's store may lose it later (the
            # owner deletes it there, a migration), and the archive then reads these.
            if (transcript is None or stored is not None) and session.capabilities.conversation:
                items = directory.conversation(session.id, 0, ARCHIVED_ITEMS).items
        except Exception as exc:
            if not apart:
                raise
            logger.warning("session %s: archived without its conversation: %s", session.id, exc)
        return transcript, items

    def _keep_and_close(
        self, session: Session, transcript: str | None, items: list[ConversationItem] | None, relaunch: str | None,
        by_agent: bool, still: Callable[[], bool] | None = None,
    ) -> None:  # fmt: skip
        """A pane here, kept and closed under its input lock: no message is held between the two, so each one held
        is counted in its archived view (`held_not_sent`), as it is then; one sent after waits, then finds it
        archived (409)."""
        directory = self.directory
        with directory.input_lock(session.id):
            if still is not None and not still():
                raise Conflict(IN_USE)
            session = session.model_copy(update={"held_inputs": directory.held_views(session.id)})
            self.archive_store.keep(session, transcript, items, relaunch)
            try:
                directory.local.close(session.id, by_agent)
            except BaseException:
                try:
                    self.archive_store.delete(session.id)
                except Exception:  # the close's error is the one to tell: this one only logged
                    logger.exception("session %s: its pane did not close, and its archived entry stays", session.id)
                raise

    def undo_cut_off(self, continued: Callable[[str], bool]) -> None:
        """Blocking. As the daemon starts: a session here kept as archived whose agent still runs in its pane, for the
        last run stopped between the two (`_keep_and_close`). It is listed again as it runs; nothing is ended by itself.
        One a timer archived goes after the timer's next run; one the owner archived is theirs to archive once more.
        Not one without its pane (its agent is still ending, `left_running.py`), nor one `continued` in a terminal,
        whose archived entry is there until that is done."""
        local = self.directory.local
        for record in local.repo.list():
            if record.interrupted_at or self.archive_store.record(record.id) is None or continued(record.id):
                continue
            try:
                if not local.runs_in_pane(record):
                    continue
                self.archive_store.delete(record.id)
            except Exception as exc:  # noqa: BLE001 - tmux does not answer, say: looked at again at the next start
                logger.warning("session %s: whether its archive stopped halfway is not known: %s", record.id, exc)
            else:
                logger.warning("session %s: its archive stopped halfway, and it still runs: listed again", record.id)

    def _bridge(self, bridge_id: str) -> bool:
        """A Remote Control session of a muxtower session archived already (`archived_bridges.py`): ended with
        it, its history kept there, so nothing more is kept. Archived on Remote Control while it is listed there
        (True); one Remote Control says still runs somewhere muxtower cannot end is only hidden here (False)."""
        remote = self.directory.source_of(bridge_id)
        if remote is None:
            return True  # Remote Control no longer lists it
        try:
            view = remote.get(bridge_id)
        except NotFound:
            return True
        if not ends_when_archived(view):
            if self.directory.marks is not None:  # by its own id: `hide` would take it for its archived session
                self.directory.marks.hide(bridge_id, True)
            return False
        remote.archive(bridge_id)
        return True
