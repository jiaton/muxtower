"""Every session, whatever its source: local tmux sessions plus the optional other sources.

The one place that knows which source a session lives in. Routes and the stream ask it; it checks the
session's capabilities and hands the action to the local services or to the owning source, so a client
gets a 409 instead of keys sent to the wrong place.
"""

import builtins
import logging
import threading
import time
from collections.abc import Callable, Collection, Hashable, Iterable, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from muxtower.agents.home import AgentHome
from muxtower.agents.processes import AgentProcesses
from muxtower.approval.models import Answers, ApprovalResult, Typed
from muxtower.approval.service import ApprovalService, send_steps
from muxtower.attachments.ports import Upload
from muxtower.attachments.store import as_pasted
from muxtower.errors import (
    SHOWS_DIALOG,
    AgentEnded,
    BoxNotKnown,
    BoxTaken,
    Conflict,
    InputDisabled,
    Invalid,
    KeysSent,
    NotFound,
    NotSent,
    Unavailable,
)
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import PANEL, AgentState
from muxtower.runtimes.shown import PROMPT_STATES, shown_is_dialog
from muxtower.runtimes.spec import ANSI, Classification, Runtime
from muxtower.sessions.anchors import ProjectAnchors
from muxtower.sessions.archive import SessionArchive
from muxtower.sessions.archived_bridges import archived_owners, bridges_of, duplicate
from muxtower.sessions.decorate import decorate
from muxtower.sessions.finding import StoredFinder
from muxtower.sessions.first_message import FirstMessages
from muxtower.sessions.folder_paths import FolderPaths, FolderSpelling
from muxtower.sessions.fresh_start import DEFAULT_MESSAGE, UNDER_WAY, with_role, without_playbook
from muxtower.sessions.held import HeldInput, HeldInputStore, HeldMessage, HeldState, Retry, held_mark
from muxtower.sessions.held_pictures import HeldPictures, PictureMissing, PictureUnreadable, whole
from muxtower.sessions.held_rows import sent_as
from muxtower.sessions.images import ImageFile, read_shown
from muxtower.sessions.left_running import STILL_RUNS
from muxtower.sessions.limit_resume import LimitResuming
from muxtower.sessions.linked_reading import LinkedReading
from muxtower.sessions.linking import Linker, NoConversation
from muxtower.sessions.live import ScreenState
from muxtower.sessions.marks import SessionMarks
from muxtower.sessions.media_reading import MediaReading
from muxtower.sessions.merged import merged
from muxtower.sessions.models import (
    AlsoWriting,
    Continues,
    Conversation,
    FreshStartMessage,
    HeldInputDelivery,
    HeldInputKind,
    HeldInputView,
    HeldPictureTrouble,
    Session,
    TriggerAsk,
    UnsentInput,
    UpdateSession,
)
from muxtower.sessions.names import AGENT, REMOTE_CONTROL, NameSeen, SessionNames
from muxtower.sessions.naming import AgentName, as_seen, chosen
from muxtower.sessions.owner_marks import OwnerMarks
from muxtower.sessions.owner_prompt import SIGN_IN, TRUST_PROMPT, UNNAMED
from muxtower.sessions.ports import (
    ClaudeProcessPort,
    ConversationLookup,
    FreshStarting,
    InlineMediaSource,
    Interruptible,
    PaneInputSource,
    SessionRecord,
    SessionSource,
    SessionSourcePort,
    ThinkingSource,
    TurnEndSource,
)
from muxtower.sessions.queued import NO_QUEUE, send_queued
from muxtower.sessions.request_ids import check_expected
from muxtower.sessions.service import SessionService
from muxtower.sessions.shell_prefix import refuse, refuse_slash, session_prefixes
from muxtower.sessions.skipping import NOT_FOR_SKIPPING, SKIPPED
from muxtower.sessions.thoughts import Thinking, gone
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS, kind_of
from muxtower.sessions.transcripts import Transcripts
from muxtower.sessions.turn_end import after_turn_end
from muxtower.sessions.typed_keys import TypedKeys
from muxtower.sessions.unseen import Unseen
from muxtower.shared.directory import Sharing
from muxtower.slash.service import parse as parse_slash
from muxtower.summaries.service import SummaryService
from muxtower.teams.ports import Checkout, TeamRecord
from muxtower.terminal.as_sent import as_sent
from muxtower.terminal.given_up import GONE, PUSH_SECONDS
from muxtower.terminal.models import NO_PICTURES, Resize, Screen, Sender, SendInput
from muxtower.terminal.service import TerminalService
from muxtower.tokens.models import SessionContext, SessionUsage
from muxtower.tokens.ports import TokenUsageSource

# A session whose agent keeps conversations but this one has none (nothing said yet, or never): the app shows it so.
NO_CONVERSATION_YET = "No conversation yet"
Capability = Literal["screen", "conversation", "resize", "terminate", "rename", "archive", "place"]
WHAT = {
    "screen": "a terminal screen", "conversation": "a structured conversation", "resize": "resizing",
    "terminate": "stopping", "rename": "renaming", "archive": "archiving", "place": "placing",
}  # fmt: skip

SHARED_SECONDS = 5.0  # how old a list `told_list` may give at most
IMAGE_ITEMS = 2000  # how far back in a conversation its images can be read
VERDICT_SLACK = 3.0  # past a runtime's own submit timings (`SubmitConfig`): the capture loop's ticks that check them
DISMISS_POLL_SECONDS = 0.05  # how often to re-read a pane while waiting for a dismissed question to close
DISMISS_WAIT_SECONDS = 2.0  # how long to wait for the prompt box: then the message stays held
PICTURES_ONLY = "this session takes pictures only"  # no pane here to paste a file's path into
TEXT_ONLY = "this session takes no pictures or files yet, only text"  # nor pictures (`Capabilities.images`)


Shown = tuple[str | None, str | None]  # a machine's name, and the owner's label for it


def _as_listed(session: Session, listed_as: dict[str, str]) -> Session:
    """A fork names its parent's Remote Control id; a parent in tmux here is listed under its own. One
    whose "parent" is a Remote Control session its own agent ran before (the same conversation, resumed
    after a restart with a new bridge) is no fork."""
    parent = listed_as.get(session.fork_of or "")
    if parent == session.id:
        return session.model_copy(update={"fork_of": None, "side_chat": False})
    return session.model_copy(update={"fork_of": parent}) if parent else session


# The names a source gives its sessions, for the rename dialog (`names.py`).
SOURCE_NAMES = {
    SessionSource.REMOTE_CONTROL: REMOTE_CONTROL,
    SessionSource.CODEX: AGENT,  # a Codex thread's name is its agent's own
    SessionSource.CODEX_SHARED: AGENT,
}


logger = logging.getLogger("muxtower.sessions")


def _is_told(session: Session) -> bool:
    """What the prompt it waits on is, is known: by a rule of its screen, or from its agent (the questions, the tool).
    Not of a bare notice that it asks something (Claude Code's `elicitation_dialog`)."""
    asked = session.pending
    return session.matched_rule is not None or (asked is not None and bool(asked.questions or asked.tool_name))


NOT_TYPED = "it could not be typed into the dialog, and is still held: look at the session before you try again"
NOT_HELD = "that held message is no longer waiting"
UNREADABLE_SECONDS = 60.0  # a held picture that cannot be read: said on its message then, and still tried
HELD_IN_LOGIN = "a message held during a login waits until that is over"
PREVIEW_CHARS = 120  # of a held message, in its notice


def _preview(text: str | None) -> str | None:
    """A held message's first line with words in it, cut short; None: it has none (pictures alone)."""
    line = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    return (line if len(line) <= PREVIEW_CHARS else line[: PREVIEW_CHARS - 1] + "…") or None


def by_remote_control(session: Session) -> bool:
    """Its messages go structured (Remote Control with no pane, a Codex shared thread): they cannot land in a
    prompt. A Claude Code pane also on Remote Control is typed into, like any pane."""
    return session.source is SessionSource.REMOTE_CONTROL or (
        session.remote_id is not None and session.capabilities.linked_thread
    )


def at_prompt(session: Session) -> bool:
    """What the session last said: it shows a dialog, or its agent's own panel."""
    return session.state in PROMPT_STATES or bool(session.pending and session.pending.kind == PANEL)


class SessionDirectory(OwnerMarks, Sharing, MediaReading, LinkedReading, LimitResuming):
    def __init__(
        self,
        local: SessionService,
        terminal: TerminalService,
        approvals: ApprovalService,
        sources: list[SessionSourcePort],
        summaries: SummaryService | None = None,
        hub_name: str = "",
        processes: ClaudeProcessPort | None = None,
        marks: SessionMarks | None = None,
        transcripts: Transcripts | None = None,
        archive: SessionArchive | None = None,
        accounts: Callable[[Session], str | None] | None = None,
    ) -> None:
        self.side_chat_clear: Callable[[str], None] | None = None
        self.local = local
        self.terminal = terminal
        self.approvals = approvals
        self.sources = sources
        self.summaries = summaries
        self.hub_name = hub_name
        self.processes = processes
        self.marks = marks
        self.transcripts = transcripts
        self.archive_store = archive
        # Set by the app: a never-linked session's conversation, looked for in its agent's store (`finding.py`).
        self.stored_finder: StoredFinder | None = None
        self._media_init()
        self._links_init()
        self.anchors = ProjectAnchors()
        self.folder_paths = FolderPaths()
        self._folder_spelling: FolderSpelling | None = None
        # Each archived session as last listed: from which session (the same object: one is never changed in place),
        # its folders spelled how, its machine shown how. Under `_listing`.
        self._archived_spelled: dict[str, tuple[Session, tuple[tuple[str | None, ...], Shown], Session]] = {}
        self._bridges_noted: set[tuple[str, str]] = set()  # (session, bridge) already kept (`note_remote_ids`)
        self.name_store: SessionNames | None = None  # every name a session went by (`names.py`), set by the app
        self.accounts = accounts  # the account a session here runs as (`agents/accounts.py`)
        self.concierge_id: str | None = None  # set by the concierge service once its session runs
        self.team: Callable[[str], TeamRecord | None] | None = None  # set by the team service: a session's role
        self.checkout: Callable[[str], Checkout] | None = None  # set by the team service: git, per folder here
        self.placed_in: Callable[[str], Checkout] | None = None  # likewise, for one folder: waits for git's answer
        self.one_listing: Callable[[], AbstractContextManager[None]] = nullcontext  # likewise: bounds a list's waits
        self.writing: Callable[[str], list[AlsoWriting]] | None = None  # set by the app: `writes/`
        # Token usage (`tokens/`), set by the app: a session's context now, for its card; its detail, read here.
        self.token_context: Callable[[str], SessionContext | None] | None = None
        self.token_detail: Callable[[Session, str | None], SessionUsage] | None = None
        # When a message last went to an agent's own server: its turn shows a moment later (`limit_resume.py`).
        self.sent_to_server: dict[str, datetime] = {}
        self.quieting: Callable[[str], bool] = lambda _: False  # set by the app: a run with nothing new goes there
        self.goes_on: Callable[[Session], Continues | None] | None = None  # set by the app: `limits_over.py`
        # set by the app: whether what an agent shows of a usage limit just hit was read (`limit_rounds.py`)
        self.limit_read: Callable[[Session], bool] = lambda _: True
        self.trigger_asks: Callable[[str], list[TriggerAsk]] | None = None  # set by the app: `triggers/`
        # set by the app: whether a Remote Control session can be continued in a terminal, and why not now
        self.continuing: Callable[[Session], tuple[bool, str | None]] | None = None
        self.older_fresh_start: Callable[[str], bool] = lambda _: False
        self.fresh_sender: Callable[[str, str | None, datetime], None] = lambda _sid, _sender, _asked: None
        self.fresh_clock: Callable[[], datetime] = lambda: datetime.now(UTC)
        self.fresh_start_message: Callable[[], str] = lambda: DEFAULT_MESSAGE  # set by the app: the owner's setting
        # The owner said no to a session's prompt, given as it was then (`notify/ended.py`); set by the app.
        self.declined: Callable[[Session], None] = lambda _: None
        # Whether a project has a team playbook (the hub knows); True where it is not known: the line naming
        # read_playbook is then kept, and read_playbook says there is none.
        self.has_playbook: Callable[[str | None], bool] = lambda _: True
        self._held: dict[str, dict[str, HeldInput]] = {}
        self._held_login: set[str] = set()
        self._look_failed: set[str] = set()  # held sessions whose last look failed, as logged (`deliver_held`)
        self.firsts = FirstMessages()  # how each session's first message has waited
        self.unseen = Unseen()  # sessions whose held messages wait for an input box that is not seen
        self.box_unseen: Callable[[str], None] = lambda _: None  # the owner told of one: set by the app (a push)
        self._login_dropped: dict[str, str] = {}
        # Serialize sends and edits for a pane. Each session its own, kept as long as this runs: who does not wait for a
        # taken one (auto-approve, `deliver_held`, a tick) would pass a session by for another's sake.
        self._input_locks: dict[str, threading.Lock] = {}
        self._held_lock = threading.Lock()
        self._clock: Callable[[], float] = time.monotonic
        self._sleep: Callable[[float], None] = time.sleep
        self._dismiss_poll: float = DISMISS_POLL_SECONDS
        self._dismiss_wait: float = DISMISS_WAIT_SECONDS
        # Where held input is kept (`held.py`), set by the app before anything sends (`load_held`); a session's whole
        # state written after each change, one write per session at a time (`_keep_held`), so the last one written is
        # the latest; a lock per stripe of sessions, so one's large pictures hold up no other.
        self.held_store: HeldInputStore | None = None
        self.typed_keys: TypedKeys | None = None  # set by the app; None: a message's key is not looked at
        # The files of its pictures, set by the app before `load_held`; None: a held message keeps copies of them.
        self.held_pictures: HeldPictures | None = None
        self._keeping_locks = [threading.Lock() for _ in range(32)]
        self._kept_held: dict[str, Hashable] = {}  # what each session's last write held (`held_mark`), under its lock
        # Linked messages that may already have arrived, under `_held_lock`. Retry sends the whole message again.
        self._linked_unsent: dict[str, list[Retry]] = {}
        self.listed: Callable[[list[Session]], object] | None = None  # set by the app: told each new list
        # When a change of the list was last told (`EventBus.told_at`), set by the app; until then `told_list` lists
        # anew.
        self.told_at: Callable[[], float] = lambda: float("inf")
        self._listed: tuple[float, list[Session]] = (float("-inf"), [])  # the latest `list()`, and when it began
        self._listing = threading.RLock()  # one `list()` at a time: those that wait for it take its result
        # The Remote Control sessions the latest `list()` left out as an archived session's (`archived_bridges.py`)
        self.bridges_of_archived: list[Session] = []

    # --- reading ------------------------------------------------------------------------------

    def source_of(self, session_id: str) -> SessionSourcePort | None:
        return next((s for s in self.sources if s.owns(session_id)), None)

    def _decorate(self, session: Session) -> Session:
        session = decorate(session, self)
        # Its Remote Control log's turn end, a node's session too: the hub reads that log.
        source = self.source_of(session.remote_id) if session.remote_id else None
        if session.remote_id and isinstance(source, TurnEndSource):
            session = after_turn_end(session, source.turn_end(session.remote_id))
        if session.node is not None or session.archived_at:
            return session
        held = self.held_views(session.id)
        with self._held_lock:
            notice = self._login_dropped.get(session.id)
        unsent = self.terminal.submits.unsent(session.id)
        if unsent is not None:
            unsent = unsent.model_copy(update={"linked_retry": False})
        else:
            with self._held_lock:
                failed = self._linked_unsent.get(session.id)
                unsent = failed[0][0].model_copy(update={"linked_retry": True}) if failed else None
        return (
            session.model_copy(update={"held_inputs": held, "login_input_notice_id": notice, "unsent": unsent})
            if held or notice or unsent
            else session
        )

    def _shown_machine(self, machine: str | None, label: str | None) -> Shown:
        """A session's machine as shown now, given how its entry has it: the owner's names (`nodes/directory.py`)."""
        return machine, label

    def _on_machine(self, session: Session, shown: Shown) -> Session:
        if shown == (session.machine, session.machine_label):
            return session
        return session.model_copy(update={"machine": shown[0], "machine_label": shown[1]})

    def held_views(self, session_id: str) -> list[HeldInputView]:
        """Its held messages as the owner sees them (`Session.held_inputs`), as they are now."""
        with self._held_lock:
            login = session_id in self._held_login  # what was typed then may be meant for it: not shown meanwhile
            return [
                HeldInputView(
                    id=key,
                    text=None if login else _preview(item.body.text),
                    delivery=HeldInputDelivery.AUTO if item.deliver_after else HeldInputDelivery.OWNER,
                    kind=HeldInputKind.FIRST if item.first else HeldInputKind.DIALOG,
                    late=item.first and item.deliver_after and self.firsts.late(session_id),
                    box_unseen=item.deliver_after and self.unseen.waits(session_id),
                    picture_trouble=item.trouble,
                )
                for key, item in self._held.get(session_id, {}).items()
            ]

    def _linked(self, local: Session, record: SessionRecord | None = None) -> Session:
        """A tmux session whose Claude Code also runs Remote Control is listed once (`merged`). `record`: its
        record, when the caller has just read it."""
        source = self.source_of(local.remote_id) if local.remote_id else None
        if source is None or local.remote_id is None:
            return local
        try:
            record = record or self.local.repo.get(local.id)
            live = self.local.live.get(local.id)
            remote = source.get(local.remote_id)
            if self.name_store:
                self.name_store.note(local.id, remote.name, REMOTE_CONTROL)
            title, origin = (live.title, live.title_origin) if live else (None, None)
            origin = as_seen(record, title, origin) if record else origin
            if remote.name and title and remote.name != title:  # named on Remote Control's side, by someone
                title, origin = remote.name, AgentName("user")
            ours = record is not None and chosen(record, title, origin)[1]
            one = merged(local, remote, named=ours)
            if one.capabilities.holds_dialog_input and (runtime := self.local.runtimes.get(one.runtime)):
                one.capabilities.holds_dialog_input = self._holds(one, runtime, one.matched_rule)
            return one
        except NotFound:
            return local

    def _locals(self) -> list[Session]:
        return [self._linked(self.local.view(record), record) for record in self.local.repo.list()]

    def recent(self, max_age: float) -> list[Session]:
        """The latest `list()` when it is younger than `max_age` seconds (the stream lists at every change),
        else a new one: for those that look on their own schedule and can take one a little old."""
        at, found = self._listed
        return found[:] if time.monotonic() - at < max_age else self.list()

    def told_list(self) -> list[Session]:
        """For the hub's own looks after a change: the latest `list()` when it began after the last change anyone was
        told of (`told_at`: a change is made, then told), so that change is in it, and it is not older than
        SHARED_SECONDS (some changes are told nobody); else a new one."""
        told = self.told_at()
        with self._listing:
            began, found = self._listed
            if began > told and time.monotonic() - began < SHARED_SECONDS:
                return found[:]
        return self.list()

    def list(self) -> list[Session]:
        """Every session once: one reported by two sources (a Remote Control session a node reports
        too) is listed from the one that owns it (`source_of`), and one merged into another entry (a
        tmux pane that also runs Remote Control, here or on a node) under that entry.

        Every client's stream asks at every change, at once: one list is made at a time, and one begun
        after a caller asked is that caller's answer too (it read everything after the change)."""
        asked = time.monotonic()
        with self._listing:
            began, found = self._listed
            if began <= asked:
                began = time.monotonic()
                with self.one_listing():
                    found = self._list()
                self._listed = (began, found)
                if self.listed is not None:
                    try:
                        self.listed(found)
                    except Exception:  # what is told of a list never keeps it from being listed
                        logger.exception("telling of a new list failed")
        return found[:]

    def _list(self) -> builtins.list[Session]:
        listed = [(source, v) for source in self.sources for v in source.views()]
        remote_ids = self.local.repo.remote_ids()
        kept_ids = self.archive_store.ids() if self.archive_store else set()
        linked = bridges_of(remote_ids, archived_owners(kept_ids, (v for _, v in listed)))
        self.bridges_of_archived = [v for source, v in listed if v.id in linked and self.source_of(v.id) is source]
        if self.archive_store:
            self.archive_store.revive(v for _, v in listed if v.id not in linked)
        ended = (self.archive_store.ended() if self.archive_store else set()) | set(linked)
        locals_ = [s for s in self._locals() if s.id not in ended]
        remotes = [(source, v) for source, v in listed if v.id not in ended]
        # Remote Control sessions a live session's agent ran before (`note_remote_ids`) are folded into it,
        # here or on a node.
        owners = {s.id for s in locals_} | {v.id for _, v in remotes if v.node is not None}
        formers = {r: sid for r, sid in remote_ids.items() if sid in owners}
        merged_into = {s.remote_id for s in locals_ if s.remote_id} | {v.remote_id for _, v in remotes if v.remote_id}
        merged_into |= set(formers)
        kept = [v for source, v in remotes if v.id not in merged_into and self.source_of(v.id) is source]
        if self.name_store:
            for v in kept:
                if v.node is None and v.source in SOURCE_NAMES:
                    self.name_store.note(v.id, v.name, SOURCE_NAMES[v.source])
        listed_as = formers | {s.remote_id: s.id for s in locals_ if s.remote_id}
        decorated = [self._decorate(_as_listed(s, listed_as)) for s in locals_ + kept]
        # After those: what a list may wait for folders not read yet (`one_listing`) is the live sessions' first.
        archived = self._archived_listed(linked, {v.id: v for _, v in listed if v.archived_at})
        archived = [_as_listed(self._continuable(s), listed_as) for s in archived]
        spelling = self.folder_paths.choose(s.cwd for s in decorated + archived if self.owns_folder(s))
        self._folder_spelling = spelling
        live = self.anchors.apply(self._folder_paths(s, spelling) for s in decorated)
        self._note_bridges(live)
        return live + self._spell_archived(archived, spelling)

    def _spell_archived(self, archived: builtins.list[Session], spelling: FolderSpelling) -> builtins.list[Session]:
        """`_folder_paths` of each, on its machine as shown now (its entry has the label it was archived with): the
        result of the last listing where nothing it depends on changed, the same object (the stream keeps its text)."""
        spelled: dict[str, str] = {}
        machines: dict[Shown, Shown] = {}  # hundreds of sessions, a few machines
        kept: dict[str, tuple[Session, tuple[tuple[str | None, ...], Shown], Session]] = {}
        for s in archived:
            machine = (s.machine, s.machine_label)
            if (shown := machines.get(machine)) is None:
                shown = machines[machine] = self._shown_machine(*machine)
            depends = (spelling.of(s, spelled) if self.owns_folder(s) else (), shown)
            was = self._archived_spelled.get(s.id)
            if was is not None and was[0] is s and was[1] == depends:
                kept[s.id] = was
            else:
                one = self._with_links(self._on_machine(self._folder_paths(s, spelling), shown))
                kept[s.id] = (s, depends, one)
        self._archived_spelled = kept
        return [kept[s.id][2] for s in archived]

    def _archived_listed(self, linked: dict[str, str], node_archived: dict[str, Session]) -> builtins.list[Session]:
        """Under Archived: all but a bridge archived on its own that duplicates its archived session's entry."""
        if not self.archive_store:
            return []
        store = self.archive_store

        def shown(s: Session) -> bool:
            owner_id = linked.get(s.id)
            record = store.record(s.id)
            if owner_id is None or record is None:
                return True
            owner = store.get(owner_id) or node_archived.get(owner_id)
            return not duplicate(s, record, owner, store.record(owner_id))

        return [s for s in store.views() if shown(s)]

    def _continuable(self, archived: Session) -> Session:
        """An archived Remote Control session whose Continue in terminal closed it but did not start it: offered
        again (Retry), from its archived entry."""
        if not self.continuing or archived.source != SessionSource.REMOTE_CONTROL:
            return archived
        offered, why = self.continuing(archived)
        if not offered:
            return archived
        caps = archived.capabilities.model_copy(update={"continue_terminal": True})
        return archived.model_copy(update={"capabilities": caps, "continue_blocked": why})

    def owns_folder(self, s: Session) -> bool:
        # A node's on_host refers to its own machine. Placement can name another filesystem.
        placed = s.placement.machine if s.placement else None
        return s.node is None and s.on_host and (not placed or placed == self.hub_name)

    def opens_links(self, session: Session) -> bool:
        """Whether files its agent links are opened here (`linked_reading.py`): its folder is this machine's, and its
        conversation can be read. Not where an archived Remote Control session was kept as items: whether one of
        those is a helper's words may not be known (`ConversationItem.helper`)."""
        if not self.owns_folder(session) or not session.capabilities.conversation:
            return False
        if session.archived_at is None or session.source != SessionSource.REMOTE_CONTROL:
            return True
        return self._transcript_of(session) is not None

    def _with_links(self, archived: Session) -> Session:
        if not self.opens_links(archived):
            return archived
        caps = archived.capabilities.model_copy(update={"linked_files": True})
        return archived.model_copy(update={"capabilities": caps})

    def main_thread(self, session: Session, shown: Conversation) -> bool:
        """Blocking. Whether `shown`, its conversation, is known to be its own agent's and not a helper's. Only an
        agent that keeps a helper's as a session like any other (OpenCode) is asked: which has no parent."""
        key = self.local.transcript_key(session.runtime)
        if path := self._kept_at(session):
            top_level = kind_of(key, path).top_level
            return top_level is None or top_level(path)
        if session.archived_at:  # kept as items
            kind = TRANSCRIPT_FORMATS.get(key or "")
            return kind is None or kind.top_level is None
        linker = self.local.linker if self.source_of(session.id) is None else None
        if linker is None or linker.conversation(session.id, 0, 1) is None:
            return True
        return shown.thread is not None and linker.top_level(session.id) == shown.thread

    def _folder_paths(self, s: Session, spelling: FolderSpelling | None = None) -> Session:
        if not self.owns_folder(s):
            return s
        return (spelling or self.folder_paths.choose([s.cwd])).session(s)

    def _note_bridges(self, live: Iterable[Session]) -> None:
        """Every session's Remote Control session, kept as its for good (a node's too: the hub lists them),
        so that once it has ended, its bridge goes with it (`ended_bridges.py`) instead of staying on its own. A
        linked pane's `remote_id` is its agent's own conversation (`remote_control` false), never noted here."""
        new = [
            (s.id, s.remote_id)
            for s in live
            if s.remote_id
            and s.capabilities.remote_control is not False
            and (s.id, s.remote_id) not in self._bridges_noted
        ]
        for session_id, remote_id in new:
            self.local.repo.note_remote_ids(session_id, [remote_id])
            self._bridges_noted.add((session_id, remote_id))

    def get(self, session_id: str) -> Session:
        found = self._get(session_id)
        found = self._folder_paths(found, self._folder_spelling)
        if found.fork_of:
            formers = self.local.repo.remote_ids()
            found = _as_listed(found, formers | {s.remote_id: s.id for s in self.local.list() if s.remote_id})
        return found

    def _get(self, session_id: str) -> Session:
        if self.archive_store and (archived := self.archive_store.get(session_id)):
            # Its own entry first, a bridge archived on its own too.
            shown = self._shown_machine(archived.machine, archived.machine_label)
            return self._with_links(self._on_machine(self._continuable(archived), shown))
        if self.archive_store:
            # The Remote Control session of a session archived here: that one (`archived_bridges.py`).
            owner = self.local.repo.remote_ids().get(session_id)
            if owner and owner != session_id and self.archive_store.record(owner):
                return self._get(owner)
        source = self.source_of(session_id)
        if source is None:
            try:
                return self._decorate(self._linked(self.local.get(session_id)))
            except NotFound:
                # A Remote Control session no longer listed that another session took on (Continue in
                # terminal, a former bridge): that one.
                owner = self.local.repo.remote_ids().get(session_id)
                if not owner or owner == session_id:
                    raise
                return self._get(owner)
        # A remote id whose agent also runs in tmux here answers with the one merged entry.
        owner = self.local.repo.remote_ids().get(session_id)  # one its agent ran before: that session now
        merged = next((s for s in self._locals() if s.remote_id == session_id or s.id == owner), None)
        if merged is None and owner is not None and owner != session_id:  # a node's session: that one
            home = self.source_of(owner)
            if home is not None and home is not source:
                try:
                    merged = home.get(owner)
                except NotFound:
                    merged = None  # gone from its node: the bridge on its own
        return self._decorate(merged or source.get(session_id))

    def live(self, session_id: str) -> Session:
        """Its view from the source that lists it, as listed (decorated), never its archived entry (which `get`
        answers first). NotFound: no source lists it. Only Continue in terminal's between-turns gate reads it
        (`continuing/`); everything else asks `get`."""
        source = self.source_of(session_id)
        if source is None:
            raise NotFound(f"unknown session {session_id}")
        return self._decorate(source.get(session_id))

    def find(self, session_id: str) -> Session | None:
        try:
            return self.get(session_id)
        except NotFound:
            return None

    def require(self, session_id: str, capability: Capability) -> Session:
        session = self.get(session_id)
        if not getattr(session.capabilities, capability):
            if capability == "conversation" and self._has_conversations(session):
                raise Conflict(NO_CONVERSATION_YET)
            raise Conflict(f"{WHAT[capability]} is not available for this session")
        return session

    def _has_conversations(self, session: Session) -> bool:
        """Its runtime keeps conversations (it names a transcript format, or runs its own server), so having none is
        "none yet"."""
        runtime = self.local.runtimes.get(session.runtime)
        return self.local.transcript_key(session.runtime) is not None or bool(runtime and runtime.config.server)

    def replied(self, session_id: str) -> tuple[str, float] | None:
        """The latest reply a turn end here came with, and when; None for a session whose turn ends are not reported
        here (a node's, Remote Control's own, one without hooks)."""
        return self.local.live_of(session_id).replied if self.local.repo.get(session_id) else None

    def names(self, session_id: str) -> Sequence[NameSeen]:
        """Blocking. Its other names, latest first (`names.py`); its past ones read from its transcript once."""
        session = self.get(session_id)
        if self.name_store is None:
            return []
        transcript, key = self.local.transcript_of(session.id), self.local.transcript_key(session.runtime)
        self.name_store.backfill(session.id, transcript, key)
        return self.name_store.offered(session.id, session.name)

    def token_usage(self, session_id: str, zone: str | None = None) -> SessionUsage:
        """Blocking. Its token usage in detail: read on its node for a node's session (`zone`: the days' time zone,
        IANA; none: the owner's). NotFound when none is read for it."""
        session = self.get(session_id)
        if isinstance(source := self.source_of(session_id), TokenUsageSource):
            return source.session_usage(session_id, zone).model_copy(update={"session_id": session_id})
        if self.token_detail is None or source is not None:
            raise NotFound("no token usage is read for this session")
        return self.token_detail(session, zone)

    def conversation(self, session_id: str, after: int, limit: int, around: int | None = None) -> Conversation:
        """From the transcript of the Claude Code in the session's pane (the whole history, also for one that
        runs Remote Control), else from the session's source. `around`: the items from that seq on, read
        where they are (a search led there): a transcript's, else as `after`."""
        session = self.require(session_id, "conversation")
        if session.archived_at and self.archive_store:
            record = self.archive_store.record(session_id)
            if around is not None and record and record.transcript and self.transcripts:
                key = self.local.transcript_key(session.runtime)
                return self.transcripts.window(session_id, record.transcript, around, limit, key)
            return self.archive_store.conversation(session_id, around - 1 if around else after, limit)
        here = self.source_of(session_id) is None
        left = session.terminal_closed and here and not self.local.transcript_of(session_id)
        if (session.interrupted_at and here) or left:
            # Its agent not running: read from where its conversation is kept, as an archived one's.
            kept = self.interrupted_transcript(session_id) or self.stored_locator(session_id, session.runtime)
            if kept is None or self.transcripts is None:
                raise Unavailable("its conversation cannot be found here (its transcript or history is gone)")
            key = self.local.transcript_key(session.runtime)
            if around is not None:
                return self.transcripts.window(session_id, kept, around, limit, key)
            return self.transcripts.conversation(session_id, kept, after, limit, key)
        path = self.local.transcript_of(session_id) if self.source_of(session_id) is None else None
        linker = self.local.linker if self.source_of(session_id) is None else None
        if not path and linker is not None and (said := linker.conversation(session_id, after, limit)) is not None:
            return said  # its agent's own server's (a linked pane): `around` is as `after` there
        if not path and linker is not None and linker.offers_conversation(session_id):
            # Its agent has no session yet (a fresh TUI: OpenCode makes one at the first message): none yet, empty.
            return Conversation(session_id=session_id, items=[], latest_seq=0)
        if path and self.transcripts:
            key = self.local.transcript_key(session.runtime)
            if around is not None:
                return self.transcripts.window(session_id, path, around, limit, key)
            return self.transcripts.conversation(session_id, path, after, limit, key)
        if around is not None:
            after = around - 1
        remote_id = session.remote_id or session_id
        if source := self.source_of(remote_id):
            return source.conversation(remote_id, after, limit).model_copy(update={"session_id": session_id})
        raise Conflict("this session has no conversation to read")

    def thinking(self, session_id: str, seq: int, thought: str) -> Thinking:
        """Blocking. A thought whole (`thoughts.py`), read where the conversation is."""
        session = self.require(session_id, "conversation")
        here = self.source_of(session_id) is None
        path = self._kept_at(session)
        if path and self.transcripts:
            key = self.local.transcript_key(session.runtime)
            found = self.transcripts.thinking(session_id, path, seq, thought, key)
        elif here and self.local.linker is not None:
            found = self.local.linker.thinking(session_id, seq, thought)
        else:
            remote_id = session.remote_id or session_id
            source = self.source_of(remote_id)
            found = source.thinking(remote_id, seq, thought) if isinstance(source, ThinkingSource) else None
        if found is None:
            raise gone()
        return found

    def image(self, session_id: str, path: str) -> ImageFile:
        """An image its conversation shows, read here if its files are here (`sessions/images.py`)."""
        here = self.owns_folder(self.get(session_id))
        return read_shown(path, self.conversation(session_id, 0, IMAGE_ITEMS).items, here)

    def _kept_at(self, session: Session) -> str | None:
        """The transcript or store its conversation is read from, as `conversation` reads it: also where its agent is
        not running."""
        path = self._transcript_of(session)
        if session.archived_at or self.source_of(session.id) is not None:
            return path
        if session.interrupted_at or (session.terminal_closed and not path):
            return self.interrupted_transcript(session.id) or self.stored_locator(session.id, session.runtime)
        return path

    def _transcript_of(self, session: Session) -> str | None:
        """The transcript its conversation is read from (a pane's, or an archived session's), if any."""
        if session.archived_at and self.archive_store:
            record = self.archive_store.record(session.id)
            return record.transcript if record else None
        return self.local.transcript_of(session.id) if self.source_of(session.id) is None else None

    def _shown_earlier(self, session_id: str, written: str) -> bool:
        session = self.get(session_id)
        path = self._transcript_of(session)
        key = self.local.transcript_key(session.runtime)
        return bool(path and self.transcripts and self.transcripts.shows(path, written, key))

    def _inline_version(self, session_id: str) -> object:
        session = self.require(session_id, "conversation")
        path = self._transcript_of(session)
        if path and self.transcripts:
            return self.transcripts.version(path, self.local.transcript_key(session.runtime))
        return session.runtime, session.remote_id

    def _inline_data(self, session_id: str, seq: int, index: int, inline_id: str | None = None) -> str:
        """The base64 of an image inside a tool's result, read again where the conversation is: its transcript (a
        pane's, or an archived session's), else its source's log (Remote Control)."""
        session = self.require(session_id, "conversation")
        path = self._transcript_of(session)
        if path and self.transcripts:
            return self.transcripts.inline(path, seq, index, self.local.transcript_key(session.runtime), inline_id)
        if inline_id is not None:
            raise NotFound("the conversation shows no such image")
        linker = self.local.linker
        if linker is not None and (data := linker.image(session_id, seq, index)) is not None:
            return data  # a linked pane's, from its server's conversation
        remote_id = session.remote_id or session_id
        source = self.source_of(remote_id)
        if isinstance(source, InlineMediaSource):
            return source.inline(remote_id, seq, index)
        raise NotFound("the conversation shows no such image")

    def transcript_paths(self) -> dict[str, str]:
        """Local sessions and the transcript their conversation is read from."""
        sessions = (s for s in self.local.list() if s.capabilities.conversation)  # none while its thread is unknown
        return {s.id: path for s in sessions if (path := self.local.transcript_of(s.id))}

    def screen(self, session_id: str, history: int) -> Screen:
        self.require(session_id, "screen")
        return self.terminal.screen(session_id, history)

    def watch_screen(self, session_id: str, history: int, watching: bool) -> None:
        """A client starts or stops watching a screen (the stream, on the event loop: never blocks)."""
        if watching:
            self.terminal.monitor.add_viewer(session_id, history)
        else:
            self.terminal.monitor.remove_viewer(session_id, history)

    # --- actions ------------------------------------------------------------------------------

    def update(self, session_id: str, patch: UpdateSession) -> Session:
        if self.source_of(session_id) is not None:  # no source offers either today
            raise Conflict("renaming and auto-approve are not available for this session")
        return self.local.update(session_id, patch)  # checks the runtime for auto-approve

    def terminate(self, session_id: str) -> None:
        """Stops it; an archived session is deleted from the archive instead."""
        if self.archive_store and self.archive_store.get(session_id):
            self.archive_store.delete(session_id)
            if self.side_chat_clear:
                self.side_chat_clear(session_id)
            self.forget_input(session_id)
            return
        if self.source_of(session_id) is not None:
            self.require(session_id, "terminate")  # no source stops sessions yet
        self.local.terminate(session_id)  # explains itself for sessions muxtower did not start

    def resize(self, session_id: str, body: Resize) -> None:
        self.require(session_id, "resize")
        logger.info("session %s: fitted to %sx%s", session_id, body.cols, body.rows)  # a fit that bounces shows here
        self.terminal.resize(session_id, body)

    def release_size(self, session_id: str) -> None:
        if self.get(session_id).capabilities.resize:  # nothing to give back otherwise
            self.terminal.release(session_id)

    def send_input(
        self, session_id: str, body: SendInput, *, fresh_start: bool = False, sender: Sender = Sender.OWNER,
        into_dialog: bool = False, restricted: bool = False,
    ) -> None:  # fmt: skip
        """`fresh_start`: typed by a fresh start of it (`sessions/fresh_start.py`), the one thing typed meanwhile.
        `sender`: whose words they are (`TerminalService.send`). `into_dialog`: they answer the dialog on its screen,
        as they do whenever it is known to wait on a prompt. A restricted message comes from an MCP tool,
        even when its sender is the owner. Serialize it with other input through its final Enter."""
        if restricted:
            with self._input_lock(session_id):
                self._send_input(session_id, body, fresh_start, sender, into_dialog, restricted)
        else:
            self._send_input(session_id, body, fresh_start, sender, into_dialog, restricted)

    def type_line(self, session_id: str, body: SendInput, begun: Callable[[], bool] | None = None) -> None:
        """Under its input lock: a line of muxtower's own (`limit_resume.py`), which never answers a dialog. `begun`:
        see `TerminalService.send`."""
        self._send_input(session_id, body, False, Sender.TEAM, False, False, answers=False, begun=begun)

    def _send_input(
        self, session_id: str, body: SendInput, fresh_start: bool, sender: Sender, into_dialog: bool, restricted: bool,
        *, answers: bool = True, begun: Callable[[], bool] | None = None,
    ) -> None:  # fmt: skip
        if not fresh_start and (starts := self.local.fresh_starts) is not None and starts.phase(session_id):
            raise Conflict(UNDER_WAY)
        session = self.get(session_id)
        if session.archived_at:
            raise Conflict("this session is archived")
        if session.terminal_closed:
            raise AgentEnded(f"{STILL_RUNS}: it takes nothing")
        if session.offline:  # its agent is not running (a Remote Control CLI ended): nobody would read it
            where = f" on {session.machine}" if session.machine else ""
            raise Conflict(f"its agent is not running{where}: it takes nothing until it runs again")
        keys = session.capabilities.keys
        if body.key is not None and keys and body.key not in keys:
            raise Conflict(f"this session takes only these keys: {', '.join(keys)}")
        # Theirs, and no fresh start, nor what one of their devices sends through MCP (a script's may look the same).
        owners = sender in (Sender.OWNER, Sender.HELD) and not fresh_start and not restricted
        if not answers and session.state in PROMPT_STATES:
            raise Conflict(SHOWS_DIALOG)
        into_dialog = into_dialog or (session.state in PROMPT_STATES and (sender is Sender.OWNER or _is_told(session)))
        source = self.source_of(session_id)
        if body.images and not session.capabilities.images:
            raise Conflict(NO_PICTURES)
        if body.attachments and source is not None:
            raise Conflict(PICTURES_ONLY if session.capabilities.images else TEXT_ONLY)
        remote = self.source_of(session.remote_id) if session.remote_id else None
        linker = self._linker(session_id) if source is None and body.text is not None else None
        if source is None and body.text is not None and not owners:  # before its agent says it got it
            self.local.owner_words.itself(session_id, as_sent(body.text))
        if linker is not None and body.text is not None and self._slash_via_terminal(session.runtime, body.text):
            # Its TUI runs its own commands (`slash_via_terminal`): typed in. Not awaited as a turn (/model,
            # /sessions start none). Messages after it are typed too until its server shows activity: it may
            # have switched session (/new, /sessions) without a word to the server.
            self.terminal.send(
                session_id,
                body,
                sender,
                into_dialog=into_dialog,
                restricted=restricted,
                kept_once_sent=not answers,
                begun=begun,
            )
            linker.typed_slash(session_id)
        elif (
            linker is not None
            and body.text is not None
            and (not linker.has_conversation(session_id) or linker.via_terminal(session_id))
        ):
            # A fresh TUI shows no session of its agent's yet: the first message is typed in, as into any pane,
            # and the TUI starts the session it shows (its link then hears of it). Not made over the API: that
            # session would not be the one the TUI shows, and showing it would mean driving the TUI's controls.
            # So too after a slash command, until its server says which session works (`via_terminal`).
            self.terminal.send(
                session_id,
                body,
                sender,
                into_dialog=into_dialog,
                restricted=restricted,
                kept_once_sent=not answers,
                begun=begun,
            )
            linker.typed(session_id)
        elif linker is not None and body.text is not None:
            # A pane linked to its agent's own server: the message goes to the session it shows, whole.
            files = self.terminal.attachments.paths(session_id, body.attachments)
            self._goes_to_server(session.id)
            linker.prompt(session_id, "".join(as_pasted(path) for path in files) + body.text, body.images)
        elif source is None and remote is not None and body.text is not None and session.capabilities.linked_thread:
            # A pane that is also a thread of its agent's shared server (Codex's app-server): the message goes
            # to the thread, whole (its files' paths ahead of the words).
            files = self.terminal.attachments.paths(session_id, body.attachments)
            text = "".join(as_pasted(path) for path in files) + body.text
            self._goes_to_server(session.id)
            remote.send_text(session.remote_id or "", text, body.images)
        elif source is None:
            # A session in tmux here: typed (or pasted) into its pane. A Claude Code one also on Remote Control
            # included: sent over Remote Control, Claude Code (2.1.3xx) takes a message for one from another
            # Claude session, asks the owner to approve it, and tells the agent it is not from its user.
            self.terminal.send(
                session_id,
                body,
                sender,
                into_dialog=into_dialog,
                restricted=restricted,
                kept_once_sent=not answers,
                begun=begun,
            )
        elif body.text is not None:
            self._goes_to_server(session.id)
            source.send_text(session_id, body.text, body.images)  # a message is sent whole; `enter` is implied
        elif body.key is not None:
            source.send_key(session_id, body.key)
        if source is None and owners and body.key is not None and session.state in PROMPT_STATES:
            self.local.owner_words.tapped(session_id)  # an answer, by its key
        if source is None and body.text is not None and body.enter and owners:
            self.local.owner_words.tapped(session_id)  # whatever the words: an agent may just have sent the same

    def _goes_to_server(self, session_id: str) -> None:
        """Before a message is passed to its agent's server: one without an answer may be in."""
        self.sent_to_server[session_id] = self.local.owner_words.clock()

    def owner_wrote(self, session_id: str) -> None:
        """What the owner just sent there goes in under a head of muxtower's (a Todo item they hand over), which no
        prompt would show as theirs. Nothing for a session whose machine keeps no such time."""
        self.local.owner_words.tapped(session_id)

    def refuse_unowned_text(self, session: Session, text: str) -> None:
        """For text from anyone but the owner (`sessions/shell_prefix.py`): Conflict when a line of it would start
        with one of the session's shell prefixes (and so run as a shell command there), or when it would start a slash
        command its runtime does not let agents send (`refuse_slash`), and whatever it says in a sign-in's terminal,
        where no agent would read it (`Session.login_terminal`)."""
        if session.login_terminal:
            raise Conflict(f"{session.name} is a sign-in, no agent: only the owner types there")
        runtime = self.local.runtimes.get(session.runtime)
        where = f"{session.name} ({session.id})"
        refuse(text, session_prefixes(session, runtime), where)
        refuse_slash(text, runtime, where)

    def _slash_via_terminal(self, runtime: str, text: str) -> bool:
        found = self.local.runtimes.get(runtime)
        return bool(found and found.config.slash_via_terminal) and parse_slash(text) is not None

    def interrupted_transcript(self, session_id: str) -> str | None:
        """An agent not running (its session interrupted): its transcript file, found by the conversation's own id
        (its account's home, else the daemon's), if it is here."""
        record = self.local.repo.get(session_id)
        if not isinstance(self.processes, ConversationLookup) or record is None or not record.agent_id:
            return None
        if isinstance(self.processes, AgentProcesses) and (scope := self.processes.scoped.get(record.runtime)):
            if record.account is not None or not scope.matches_home(record.launch_home):
                return None
            return scope.transcript_for(record.agent_id)
        if record.account is not None:
            readers = self.local.account_readers
            home = AgentHome(record.account.runtime, record.account.root)
            return readers.transcript(home, record.agent_id) if readers else None
        found: str | None = self.processes.transcript_for(record.agent_id)
        return found

    def stored_locator(self, session_id: str, runtime: str) -> str | None:
        """Where an agent that keeps its conversations in its own store (OpenCode's database) keeps this one: by the
        agent's id of it (`SessionRecord.agent_id`, which its link set), else found in its store (`finding.py`). None:
        not such an agent, or not there."""
        kind = TRANSCRIPT_FORMATS.get(self.local.transcript_key(runtime) or "")
        record = self.local.repo.get(session_id)
        if kind is None or kind.locate is None or record is None:
            return None
        agent = record.agent_id
        if not agent and self.stored_finder is not None:  # never linked: looked for by its folder and time
            agent = self.stored_finder.of(record)
        return kind.locate(agent) if agent else None

    def upload(self, session_id: str, name: str, media_type: str) -> Upload:
        """A file for a message to this session, saved here (`attachments/`): only for one in a pane here."""
        session = self.get(session_id)
        if session.archived_at:
            raise Conflict("this session is archived")
        if self.source_of(session_id) is not None:
            raise Conflict(PICTURES_ONLY if session.capabilities.images else TEXT_ONLY)
        return self.terminal.attachments.begin(session_id, name, media_type)

    def _dialog_runtime(self, session: Session) -> Runtime | None:
        runtime = self.local.runtimes.get(session.runtime)
        if session.capabilities.screen and runtime and runtime.has_dialogs:
            return runtime
        return None

    def _holds(self, session: Session, runtime: Runtime, rule: str | None) -> bool:
        """Text sent while the dialog `rule` matched shows waits. A message to a pane that is a thread of its agent's
        shared server goes to that thread (`send_input`), so no Enter of it can answer the dialog."""
        source = self.source_of(session.remote_id) if session.remote_id else None
        return runtime.holds_input(rule, typed=source is None or not session.capabilities.linked_thread)

    def _at_prompt(self, session: Session) -> bool:
        runtime = self._dialog_runtime(session)
        return bool(runtime and self._holds(session, runtime, session.matched_rule) and at_prompt(session))

    def typed_mark(self) -> int:
        """Before a send whose sender must know it went: `sent_after` then looks at that message only."""
        return self.terminal.submits.mark()

    def typed_id(self, session_id: str) -> str | None:
        """What this thread typed last into this pane, by its id (`SubmitChecks.proved` says it when it went late)."""
        return self.terminal.submits.typed_id(session_id)

    def longest_verdict(self) -> float:
        """Seconds a message can take from a send to its verdict (`sent_after`), whatever its runtime, one left there
        before it sent first."""
        waits = [r.config.submit.verdict_after for r in self.local.runtimes.values() if r.config.submit]
        return max(waits, default=0.0) + PUSH_SECONDS + VERDICT_SLACK

    def sent_after(self, session_id: str, mark: int) -> bool | None:
        """Blocking, a few seconds at most. Whether what was typed into this pane since `mark` went: False when
        it stayed in the input box, its Enter not taken (`Session.unsent`); None when that cannot be told (another
        source's, a node's, or no verdict in time). Never called under the pane's input lock."""
        if self.source_of(session_id) is not None:
            return None
        try:
            record = self.local.record(session_id)
        except NotFound:
            return None
        runtime = self.local.runtime_of(record)
        config = runtime.config.submit if runtime else None
        if config is None:
            return True
        wait = config.verdict_after + VERDICT_SLACK
        return self.terminal.submits.outcome(session_id, mark, wait)

    def send_if_no_dialog(self, session_id: str, body: SendInput, *, key: str | None = None) -> bool:
        """Send a teammate's message only after checking the pane under the same lock as owner input. `key`: this very
        message's; one that went in by it before is not typed again (True), nor one of which that is not known
        (MaybeTyped). A second request for it waits at the lock until the first has ended."""
        keys = self.typed_keys if key is not None else None
        with self._input_lock(session_id):
            if keys is not None and keys.typed(key or ""):
                return True
            if self._first_waiting(session_id) is not None or self.get(session_id).login_terminal:
                return False
            state = self.get(session_id).state
            after_error = bool(body.after_error) and state == AgentState.ERROR
            if linked := self._linker(session_id) is not None:
                if not (state == AgentState.IDLE or after_error) or not self._takes_message(session_id):
                    return False  # a linked session takes a message only between turns (`_send_or_hold_linked`)
            if self.get(session_id).needs_attention and not after_error:
                return False
            if self._dialog_shows(session_id):
                return False
            if after_error and not linked and not self._box_empty(session_id):
                return False
            if keys is not None:
                keys.begin(key or "")
            try:
                self.send_input(session_id, body, sender=Sender.TEAM)
            except Exception:
                if keys is not None:
                    keys.end(key or "", went=False)
                raise
            if keys is not None:
                keys.end(key or "", went=True)
            return True

    def _dialog_shows(self, session_id: str) -> bool:
        """Before an ordinary message goes in, under its input lock: a dialog or a panel is on its screen, read now,
        or was when it was last looked at. Conflict when the screen cannot be read."""
        shown = self._input_screen(session_id, required=True)
        return shown_is_dialog(shown) or at_prompt(self.get(session_id))

    def box_state(self, session_id: str) -> BoxState:
        """What its agent's input box holds now (`TerminalService.box_state`), on whichever machine it runs."""
        return self.terminal.box_state(session_id)

    def _box_empty(self, session_id: str) -> bool:
        """Its pane's input box shows for certain, with nothing in it (`Runtime.composer_empty`); a session with no
        pane here takes its messages whole, and has none. Raises why it does not, where that is known."""
        if self.source_of(session_id) is not None:
            return True
        record = self.local.record(session_id)
        runtime = self.local.runtime_of(record)
        if runtime is None:
            return False
        captured = self.local.tmux.capture_box(record.pane)
        self.terminal.note_cursor(session_id, runtime, captured)
        if captured is not None and runtime.composer_empty(*captured):
            return True
        if runtime.reads_box:
            state = runtime.box_state(captured)
            if state is BoxState.DISABLED:
                raise InputDisabled
            if state is BoxState.NOT_KNOWN:
                raise BoxNotKnown
        return False

    def _input_screen(self, session_id: str, *, required: bool = False, answers: bool = False) -> Classification | None:
        """The screen of its pane here, read now. `required`: a Conflict when it cannot be, or its pane is gone.
        `answers`: what is typed would answer the dialog on it."""
        if self.source_of(session_id) is not None:
            return None
        try:
            self._has_terminal(session_id)
            record = self.local.record(session_id)
        except AgentEnded:
            if required:
                raise
            return None
        except NotFound:
            return None
        runtime = self.local.runtime_of(record)
        if runtime is None or not runtime.has_dialogs:
            return None
        captured = self.local.tmux.capture_sized(record.pane)
        if captured is None and required:
            raise Conflict("the terminal screen could not be checked")
        shown = None
        if captured is not None:
            # By its words alone: a dialog that only the text cursor tells to be quoted is in a draft whose box does not
            # show, and what is sent would be typed into that. It waits, as at a dialog.
            # To answer one, the cursor has to agree: into a draft that quotes a dialog no answer goes.
            text, width, cursor = captured
            shown = runtime.classify(text, width=width, cursor=cursor if answers else None)
        if shown_is_dialog(shown):
            assert shown is not None
            if shown.login:
                self._mark_login(session_id)
            elif not shown.deliver_after:
                self._require_owner(session_id)
        return shown

    def accept_suggestion(self, session_id: str, text: str) -> None:
        """Send the prompt its agent suggests (`Session.suggestion`), as it is: read again from its screen
        first, still that one, its input line still empty and no dialog up; else nothing is sent."""
        if (source := self.source_of(session_id)) is not None:
            if not isinstance(source, PaneInputSource):
                raise Conflict("this session has no suggested prompt to send")
            source.accept_suggestion(session_id, text)
            return
        self._has_terminal(session_id)
        record = self.local.record(session_id)
        runtime = self.local.runtime_of(record)
        said = runtime.config.suggestion if runtime else None
        if runtime is None or said is None:
            raise Conflict("this agent suggests no prompts")
        if self.get(session_id).state not in (AgentState.IDLE, AgentState.UNKNOWN):
            raise Conflict("it is not waiting at its prompt")
        ansi = self.local.tmux.capture(record.pane, ansi=True) or ""
        if shown_is_dialog(runtime.classify(ANSI.sub("", ansi))):
            raise Conflict("it is showing a dialog")
        if runtime.suggestion_of(ansi) != text.strip():
            raise Conflict("that suggestion is no longer there")
        for step in said.accept:
            if step.key:
                self.local.tmux.send_key(record.pane, step.key)
            elif step.text:
                self.local.tmux.send_text(record.pane, step.text)
        self._clear_login_notice(session_id)
        self.terminal.monitor.wake()

    def send_now(self, session_id: str) -> None:
        """Send in at once what waits in its agent's queue (`Session.queue`): see `queued.py`."""
        if (source := self.source_of(session_id)) is not None:
            if not isinstance(source, PaneInputSource):
                raise Conflict(NO_QUEUE)
            source.send_now(session_id)
            return
        self._has_terminal(session_id)
        send_queued(self.local, self.local.record(session_id), self.get(session_id).state)
        self.terminal.monitor.wake()

    def resolve_unsent(self, session_id: str, unsent_id: str, *, send: bool) -> None:
        """Resolve the visible notice by id. A terminal message takes precedence over queued linked retries."""
        if (source := self.source_of(session_id)) is not None:
            if not isinstance(source, PaneInputSource):
                raise NotFound(GONE)
            source.resolve_unsent(session_id, unsent_id, send=send)
            return
        if send:
            self._has_terminal(session_id)
        with self._input_lock(session_id):
            if self.terminal.submits.unsent(session_id) is None:
                with self._held_lock:
                    retries = self._linked_unsent.get(session_id)
                    visible = retries[0] if retries else None
                if visible is not None:
                    if visible[0].id != unsent_id:
                        raise NotFound(GONE)
                    self._resolve_linked(session_id, visible, send=send)
                    return
            self.terminal.submits.resolve(session_id, unsent_id, send=send)
        self.terminal.monitor.wake()

    def _resolve_linked(self, session_id: str, visible: Retry, *, send: bool) -> None:
        """Under the input lock. A refusal leaves the same retry visible, including across a restart."""
        if send:
            body = whole(visible[1], self.held_pictures)
            if self._linker(session_id) is None:
                raise Conflict("the link to its agent is down")
            self._may_go(session_id)
            self.send_input(session_id, body)
        with self._held_lock:
            retries = self._linked_unsent.get(session_id)
            if not retries or retries[0][0] is not visible[0]:
                return  # the session was forgotten meanwhile
            _, message = retries.pop(0)
            if not retries:
                del self._linked_unsent[session_id]
        self._keep_held(session_id)
        self.drop_message(message)
        self.terminal.monitor.sessions_changed()

    def _has_terminal(self, session_id: str) -> None:
        """Before its pane here is read or typed into (`SessionService.require_pane`)."""
        if (record := self.local.repo.get(session_id)) is not None:
            self.local.require_pane(record)

    def input_lock(self, session_id: str) -> threading.Lock:
        """What every send and edit of a pane's input goes under (the typed-message check too)."""
        return self._input_lock(session_id)

    def _input_lock(self, session_id: str) -> threading.Lock:
        return self._input_locks.setdefault(session_id, threading.Lock())  # atomic: all get the same one

    def send_or_hold(self, session_id: str, body: SendInput) -> bool:
        """The owner's text goes straight into a focused field, or waits through a choice dialog.

        With no dialog and only messages waiting for the owner held, new text goes in at once, ahead of them.
        The owner decides what to do with those held messages.
        """
        self._has_terminal(session_id)
        with self._input_lock(session_id):
            if body.text is not None and self._linker(session_id) is not None:
                return self._send_or_hold_linked(session_id, body)
            if body.text is not None:
                session = self.get(session_id)
                if session.archived_at:
                    raise Conflict("this session is archived")
                shown = self._input_screen(session_id, required=True)
                if session.pending and session.pending.login:
                    self._mark_login(session_id)
                if shown and shown.takes_text:
                    if body.dialog_rule is not None and body.dialog_rule != shown.rule:
                        raise Conflict("that text dialog is no longer open")
                    if body.images or body.attachments:
                        raise Conflict("the dialog takes text only")
                    self._type_into_dialog(session_id, body)
                    self._clear_login_notice(session_id)
                    return False
                if body.dialog_rule is not None or (session.pending and session.pending.takes_text):
                    raise Conflict("that text dialog is no longer open")
                if body.images and not session.capabilities.images:
                    raise Conflict(NO_PICTURES)  # now, not once it was held: nobody would see that refusal
                runtime = self._dialog_runtime(session)
                first = self._first_waiting(session_id) is not None  # in every runtime, what follows it waits behind it
                if first or (runtime and self._holds(session, runtime, shown.rule if shown else session.matched_rule)):
                    cached_prompt = self._at_prompt(session)
                    dialog = shown_is_dialog(shown) or cached_prompt
                    automatic = not dialog or bool(shown and shown.deliver_after)
                    if cached_prompt and (runtime is None or session.matched_rule not in runtime.deliver_after):
                        automatic = False
                    with self._held_lock:
                        waiting = self._held.get(session_id, {})
                        held = first or dialog or any(item.deliver_after for item in waiting.values())
                    if held:
                        message = self.held_message(body)
                        with self._held_lock:
                            waiting = self._held.setdefault(session_id, {})
                            waiting[uuid4().hex] = HeldInput(message, automatic or first)
                            if (shown and shown.login) or (session.pending and session.pending.login):
                                self._held_login.add(session_id)
                        self._keep_held(session_id)
                        self.terminal.monitor.sessions_changed()
                        return True
            elif self.held(session_id):
                self._observe_held_login(session_id)
            self.send_input(session_id, body)
            if body.text is not None:
                self._clear_login_notice(session_id)
            return False

    def _send_or_hold_linked(self, session_id: str, body: SendInput) -> bool:
        """A linked pane's message (under its input lock): sent while its session is idle and nothing that goes in by
        itself waits before it (as in `send_or_hold`); else held, and sent by itself at its next idle
        (`_deliver_session_input`). OpenCode would take a message while it works too; holding it here keeps what it
        does then out of the question."""
        session = self.get(session_id)
        if session.archived_at:
            raise Conflict("this session is archived")
        if body.dialog_rule is not None:
            raise Conflict("that text dialog is no longer open")
        with self._held_lock:
            waiting = self._held.get(session_id, {})
            before_it = any(item.deliver_after for item in waiting.values())
            held = session.state != AgentState.IDLE or before_it or not self._takes_message(session_id)
        if held:
            message = self.held_message(body)
            with self._held_lock:
                self._held.setdefault(session_id, {})[uuid4().hex] = HeldInput(message, True)
            self._keep_held(session_id)
            self.terminal.monitor.sessions_changed()
            return True
        self.send_input(session_id, body)
        return False

    def _deliver_linked(self, session_id: str, key: str) -> None:
        """One held message to a linked pane. Nothing sent (the link went down, no conversation yet): it goes back
        at the head of the queue. Its send tried and failed (it may have reached the server): not tried again by
        itself, but said as unsent, for the owner to send again or let go."""
        if (body := self._read_waiting(session_id, key)) is None:
            return
        item = self._take_item(session_id, key)
        try:
            self.send_input(session_id, body)
        except (NotSent, NoConversation):
            self._put_back(session_id, key, replace(item, deliver_after=True))
        except Exception:  # noqa: BLE001 - its text is not logged
            logger.warning("a held message to %s could not be sent: said as unsent", session_id)
            with self._held_lock:
                retry = UnsentInput(id=uuid4().hex, at=datetime.now(UTC))
                self._linked_unsent.setdefault(session_id, []).append((retry, item.body))
            self._keep_held(session_id)
            self.terminal.monitor.sessions_changed()
        else:
            self.drop_message(item.body)

    def held_message(self, body: SendInput) -> HeldMessage:
        """What the owner sent, to be held: its pictures written to files of their own. TooLarge, Unavailable or Invalid
        when they cannot be, and nothing of it is kept. Can take long: never under `_held_lock`."""
        message = sent_as(body)
        if self.held_pictures is None or not message.copies:
            return message
        return replace(message, copies=(), pictures=self.held_pictures.keep(message.copies))

    def drop_message(self, message: HeldMessage) -> None:
        """Sent, or dropped, its rows written without it: once for each message."""
        if self.held_pictures is not None and message.pictures:
            self.held_pictures.let_go(message.pictures)

    def _read_held(self, session_id: str, input_id: str) -> SendInput:
        """A held message whole, before it is taken out: NotFound, PictureMissing or PictureUnreadable, and it stays
        as it is, where it is."""
        with self._held_lock:
            item = self._held.get(session_id, {}).get(input_id)
        if item is None:
            raise NotFound(NOT_HELD)
        try:
            body = whole(item.body, self.held_pictures)
        except PictureMissing:
            self._note_pictures(item, HeldPictureTrouble.MISSING)
            raise
        self._note_pictures(item, None)
        return body

    def _read_waiting(self, session_id: str, key: str) -> SendInput | None:
        """`_read_held` for one about to go by itself. None: not now. A picture of it is gone: it waits for the owner,
        and what is behind it goes on. One cannot be read now: tried again at the next look, and said on it after a
        while."""
        try:
            return self._read_held(session_id, key)
        except PictureMissing:
            logger.warning("session %s: a picture of a held message is missing: it waits for the owner", session_id)
            with self._held_lock:
                if (item := self._held.get(session_id, {}).get(key)) is not None:
                    item.deliver_after = False
            self._keep_held(session_id)
            self.terminal.monitor.sessions_changed()
        except PictureUnreadable as exc:
            with self._held_lock:
                item = self._held.get(session_id, {}).get(key)
            if item is not None:
                now = time.monotonic()
                if item.unread_since is None:
                    item.unread_since = now
                    why = type(exc.__cause__).__name__
                    logger.warning("session %s: a picture of a held message cannot be read: %s", session_id, why)
                elif now - item.unread_since >= UNREADABLE_SECONDS:
                    self._note_pictures(item, HeldPictureTrouble.UNREADABLE)
        return None

    def _note_pictures(self, item: HeldInput, trouble: HeldPictureTrouble | None) -> None:
        if trouble is None:
            item.unread_since = None
        if item.trouble != trouble:
            item.trouble = trouble
            self.terminal.monitor.sessions_changed()

    def forget_input(self, session_id: str) -> None:
        """Its session is gone (deleted, or archived: what was held then is counted into its archived view's notice,
        `SessionArchive.keep`)."""
        with self._held_lock:
            retries = self._linked_unsent.pop(session_id, [])
            messages = [item.body for item in self._held.pop(session_id, {}).values()] + [body for _, body in retries]
            self._held_login.discard(session_id)
            self._login_dropped.pop(session_id, None)
        self.firsts.forget(session_id)
        self.unseen.look(session_id, seen=True)
        self._keep_held(session_id)
        for message in messages:
            self.drop_message(message)

    def input_ended(self, session_id: str) -> None:
        """Its agent stopped running here: ended for good (its record gone, or archived), what it held is let go
        (`forget_input`); interrupted (its machine restarted under it), its held messages stay, each now waiting for
        the owner: what was meant to go in by itself after a dialog would land in another run of its agent."""
        record = self.local.repo.get(session_id)
        if record is not None and record.interrupted_at is not None:
            self._require_owner(session_id, first_too=True)
        else:
            self.forget_input(session_id)

    def load_held(self, store: HeldInputStore) -> None:
        """What was held when the daemon last stopped, read back before anything sends: kept here from now on. That
        of a session no longer known here (its record gone, and no source's) is deleted: nothing would reach it."""
        found = store.load()
        named = {session_id: state.pictures for session_id, state in found.items()}
        for session_id in [sid for sid in found if self.local.repo.get(sid) is None and self.source_of(sid) is None]:
            del found[session_id]
            try:
                store.save(session_id, HeldState())
            except Exception:  # noqa: BLE001 - tried again at the next start
                logger.exception("session %s: its held input could not be deleted", session_id)
            else:
                del named[session_id]
                logger.info("session %s: held input of a session no longer known deleted", session_id)
        if self.held_pictures is not None:  # every row was read: a file none names is of no message
            there = self.held_pictures.start(named)
            for state in found.values():
                for message in [item.body for _, item in state.items] + [body for _, body in state.retries]:
                    self.held_pictures.name(message.pictures)
                for _, item in state.items:
                    if there is not None and not there.issuperset(item.body.pictures):
                        item.trouble = HeldPictureTrouble.MISSING
        with self._held_lock:
            for session_id, state in found.items():
                if state.items:
                    self._held[session_id] = dict(state.items)
                if state.login:
                    self._held_login.add(session_id)
                if state.login_notice:
                    self._login_dropped[session_id] = state.login_notice
                if state.retries:
                    self._linked_unsent[session_id] = state.retries
                self._kept_held[session_id] = held_mark(state)
            self.held_store = store
        if found:
            logger.info("held input read back for %d session(s)", len(found))

    def _keep_held(self, session_id: str) -> None:
        """Writes the session's held input as it is now (call it after each change, outside `_held_lock`). A write
        that fails is logged; what is held stays held here, only a restart would lose it."""
        if self.held_store is None:
            return
        self._convert(session_id)
        with self._keeping_locks[hash(session_id) % len(self._keeping_locks)]:
            with self._held_lock:
                state = HeldState(
                    items=[(k, replace(i)) for k, i in self._held.get(session_id, {}).items()],
                    login=session_id in self._held_login,
                    login_notice=self._login_dropped.get(session_id),
                    retries=list(self._linked_unsent.get(session_id, [])),
                )
            mark = held_mark(state)
            if self._kept_held.get(session_id, held_mark(HeldState())) == mark:
                return  # nothing changed since the last write (the login mark set again, say)
            if self.held_pictures is not None:
                self.held_pictures.writing(session_id, state.pictures)
            try:
                self.held_store.save(session_id, state)
            except Exception:  # noqa: BLE001 - never its text
                self._kept_held[session_id] = None  # unknown: even an empty state must be written next time
                logger.exception("session %s: its held input could not be kept", session_id)
                return
            if self.held_pictures is not None:
                self.held_pictures.written(session_id, state.pictures)
            if state.empty:
                self._kept_held.pop(session_id, None)
            else:
                self._kept_held[session_id] = mark

    def _convert(self, session_id: str) -> None:
        """Copies of pictures, in rows from before the files, put into files as those rows are written again. One that
        cannot be keeps its copies, and is tried again with the next write."""
        if self.held_pictures is None:
            return
        with self._held_lock:
            retries = self._linked_unsent.get(session_id, [])
            messages = [item.body for item in self._held.get(session_id, {}).values()] + [body for _, body in retries]
        for message in messages:
            if not message.copies:
                continue
            try:
                names = self.held_pictures.keep(message.copies, new=False)
            except Exception as exc:  # noqa: BLE001 - kept as it is
                logger.warning("session %s: a held message keeps its pictures in its row: %s", session_id, exc)
                continue
            filed, put = replace(message, copies=(), pictures=names), False
            with self._held_lock:
                for item in self._held.get(session_id, {}).values():
                    if item.body is message:
                        item.body, put = filed, True
                retries = self._linked_unsent.get(session_id, [])
                for index, (retry, body) in enumerate(retries):
                    if body is message:
                        retries[index], put = (retry, filed), True
            if not put:  # sent or let go meanwhile
                self.drop_message(filed)

    def _require_owner(self, session_id: str, *, first_too: bool = False) -> None:
        """What was to go in by itself waits for the owner. Not a first message still waiting for its agent, nor what
        waits behind it, unless `first_too`: a dialog at its start (trust this folder?) is no reason to."""
        if not first_too and self._first_waiting(session_id) is not None:
            return
        with self._held_lock:
            changed = False
            for item in self._held.get(session_id, {}).values():
                if item.deliver_after:
                    item.deliver_after = False
                    changed = True
        if changed:
            self._keep_held(session_id)
            self.terminal.monitor.sessions_changed()

    def _clear_login_notice(self, session_id: str) -> None:
        with self._held_lock:
            cleared = self._login_dropped.pop(session_id, None)
        if cleared:
            self._keep_held(session_id)
            self.terminal.monitor.sessions_changed()

    def _mark_login(self, session_id: str) -> None:
        with self._held_lock:
            others = any(not item.first for item in self._held.get(session_id, {}).values())
            marked = others and session_id not in self._held_login  # a first message goes by itself all the same
            if marked:
                self._held_login.add(session_id)
        if marked:
            self._keep_held(session_id)

    def _observe_held_login(self, session_id: str) -> None:
        self._input_screen(session_id)
        session = self.get(session_id)
        if session.pending and session.pending.login:
            self._mark_login(session_id)

    def _put_back(self, session_id: str, input_id: str, item: HeldInput, after: Collection[str] = ()) -> None:
        """At the head: it was the next to go; or behind those of `after` that still wait."""
        with self._held_lock:
            waiting = self._held.get(session_id, {})
            ahead = {key: held for key, held in waiting.items() if key in after}
            self._held[session_id] = {**ahead, input_id: item, **waiting}
        self._keep_held(session_id)
        self.terminal.monitor.sessions_changed()

    def _take_item(self, session_id: str, input_id: str) -> HeldInput:
        with self._held_lock:
            waiting = self._held.get(session_id)
            if waiting is None or input_id not in waiting:
                raise NotFound(NOT_HELD)
            item = waiting.pop(input_id)
            if not waiting:
                del self._held[session_id]
                self._held_login.discard(session_id)
        self._keep_held(session_id)
        self.terminal.monitor.sessions_changed()
        return item

    # A new session's first message (`first_message.py`)

    def hold_first(self, session_id: str, message: HeldMessage) -> None:
        """`message`: made before its session was started (`held_message`), so that a start never lacks it."""
        with self._input_lock(session_id):
            with self._held_lock:
                self._held[session_id] = {uuid4().hex: HeldInput(message, True, first=True)}
            self._keep_held(session_id)
        self.terminal.monitor.sessions_changed()

    def _first_waiting(self, session_id: str) -> str | None:
        """The first message that still waits for its agent, by its id; None: none, or it waits for the owner."""
        with self._held_lock:
            items = self._held.get(session_id, {}).items()
            return next((key for key, item in items if item.first and item.deliver_after), None)

    def _deliver_first(self, session: Session, key: str) -> None:
        """Types it in once its agent is ready; one look at it (under its input lock)."""
        late = self.firsts.late(session.id)
        seen = True
        try:
            shown = self._input_screen(session.id, required=True)
        except Conflict:
            return
        if session.pending and session.pending.login:
            self._mark_login(session.id)
        if (shown and shown.login) or (session.pending and session.pending.login):
            self.firsts.dialog(session.id)
        else:
            self._leave_login(session.id)
            if shown_is_dialog(shown) or at_prompt(session):
                self.firsts.dialog(session.id)
            elif session.state == AgentState.BUSY:
                self.firsts.look(session.id, False)
                if self._turn_told(session):
                    # Someone set it to work (in its terminal): what this message was the first word of is under way.
                    self._require_owner(session.id, first_too=True)
            else:
                try:
                    ready = self._ready_for_first(session.id)
                except BoxNotKnown:
                    ready = seen = False
                if self.firsts.look(session.id, ready):
                    seen = self._send_first(session.id, key)
        self._note_box(session.id, seen=seen)
        if self.firsts.late(session.id) != late:
            self.terminal.monitor.sessions_changed()

    def _turn_told(self, session: Session) -> bool:
        """Whether a session at work is in a turn, by its agent's hooks. Its screen alone is no word for it: what an
        agent does as it starts (Codex's MCP servers) reads as work too, also after its box first showed. The hook
        itself is asked, not `state_source`: in most turns the screen shows the work as well, and is named there. With
        no hooks, work after its box has shown ready is taken for a turn."""
        runtime = self.local.runtimes.get(session.runtime)
        if runtime is None or not runtime.config.hooks:
            return self.firsts.drawn(session.id)
        hook = self.local.live_of(session.id).hook
        return hook is not None and hook.state == AgentState.BUSY

    def _ready_for_first(self, session_id: str) -> bool:
        try:
            return self.terminal.runs(self.local.record(session_id)) and self._box_empty(session_id)
        except InputDisabled:
            return False

    def _send_first(self, session_id: str, key: str) -> bool:
        """Into its pane, always: one just started may not be known yet as a thread of its agent's shared server.
        False: its input box was not seen, right before."""
        if (body := self._read_waiting(session_id, key)) is None:
            return True
        item = self._take_item(session_id, key)
        try:
            self.terminal.send(session_id, body, Sender.HELD)
        except (BoxTaken, BoxNotKnown, InputDisabled, AgentEnded) as exc:  # before anything was typed
            self._put_back(session_id, key, item)
            return not isinstance(exc, BoxNotKnown)
        except Exception:  # noqa: BLE001 - a paste may have landed; never retry it blindly
            logger.warning("the first message to %s could not be sent", session_id)
            self._put_back(session_id, key, replace(item, deliver_after=False))
        else:
            self.drop_message(item.body)
            self.firsts.forget(session_id)
        return True

    def _note_box(self, session_id: str, *, seen: bool) -> None:
        """Whether the input box that what is held here waits for was seen: said on it (`HeldInputView.box_unseen`),
        and to the owner once it has not been for a while."""
        changed = self.unseen.look(session_id, seen=seen)
        if self.unseen.due(session_id):
            self.box_unseen(session_id)
        if changed:
            self.terminal.monitor.sessions_changed()

    def _wait_question_dismissed(self, session_id: str, runtime: Runtime) -> ScreenState | None:
        """Polls the pane until the dismissed question leaves and the prompt box shows (confirmed on two reads
        so a mid-redraw frame or follow-up dialog is never typed into). None: not in time, or its pane is gone."""
        record = self.local.record(session_id)
        deadline = self._clock() + self._dismiss_wait
        ready = False
        while (captured := self.local.tmux.capture_sized(record.pane)) is not None:
            text, width, _ = captured
            current = runtime.classify(text, width=width)
            if current.login:
                self._mark_login(session_id)
                return None
            clear = current.box_shown is True and not shown_is_dialog(current) and not current.unsure
            if clear and ready:
                now = time.monotonic()
                return ScreenState(current, text, now, box_since=now, read_at=now, width=width)
            ready = clear
            if self._clock() >= deadline:
                return None
            self._sleep(self._dismiss_poll)
        return None

    def send_held(
        self, session_id: str, input_id: str, *, box_unseen_ok: bool = False, skip_question: str | None = None
    ) -> None:
        """The owner's Send of a held message once no dialog is up: as they would send any, told why when it cannot
        go; it stays held then, in its place. Never into a dialog (`resolve_held` with `type_now` does that).
        `box_unseen_ok`: the owner's word to type it though the input box cannot be seen (`SendInput`).
        `skip_question`: the question they see (`PendingAction.request_id`, its `can_skip`), left first."""
        with self._input_lock(session_id):
            if skip_question is None:
                self._send_held(session_id, input_id, box_unseen_ok)
                return
            self._skip_question(session_id, input_id, skip_question)
            try:
                self._send_held(session_id, input_id, box_unseen_ok)
            except Conflict as exc:
                raise KeysSent(f"{SKIPPED} Why: {exc}") from exc
            except Exception as exc:  # noqa: BLE001 - it may contain the text
                logger.warning("session %s: not sent after a skipped question: %s", session_id, type(exc).__name__)
                raise KeysSent(SKIPPED) from None

    def _skip_question(self, session_id: str, input_id: str, asked: str) -> None:
        """Under its input lock: leaves the question the owner saw, and returns once its agent's input box is back.
        All that would keep the message from going is looked at before the one key. `KeysSent`: the key went, the box
        was not seen, and nothing presses again."""
        session = self.get(session_id)
        with self._held_lock:
            waiting = self._held.get(session_id, {})
            if (item := waiting.get(input_id)) is None:
                raise NotFound(NOT_HELD)
            if session_id in self._held_login:
                raise Conflict(HELD_IN_LOGIN)
            ahead = list(waiting.values())[: list(waiting).index(input_id)]
            waits = not item.deliver_after and not item.first and not any(other.deliver_after for other in ahead)
        runtime = self._dialog_runtime(session)
        here = self.source_of(session_id) is None and self._linker(session_id) is None
        if not waits or not here or runtime is None or session.archived_at or session.login_terminal:
            raise Conflict(NOT_FOR_SKIPPING)
        if (starts := self.local.fresh_starts) is not None and starts.phase(session_id):
            raise Conflict(UNDER_WAY)
        body = self._read_held(session_id, input_id)  # its pictures too
        self.terminal.attachments.paths(session_id, body.attachments)
        left = self.approvals.skip_question(session_id, asked)
        try:
            screen = self._wait_question_dismissed(session_id, runtime)
        finally:
            with self.approvals.pressing(session_id):  # a second tap that waited for this one presses nothing
                self.terminal.monitor.wake()
        if screen is None:
            raise KeysSent(SKIPPED)
        self.local.clear_question_hook(session_id, left, screen)

    def _send_held(self, session_id: str, input_id: str, box_unseen_ok: bool) -> None:
        """Under its input lock."""
        with self._held_lock:
            waiting = self._held.get(session_id, {})
            if input_id not in waiting:
                raise NotFound(NOT_HELD)
            ahead = list(waiting)[: list(waiting).index(input_id)]
            first = waiting[input_id].first
        if self._dialog_shows(session_id):
            raise Conflict(SHOWS_DIALOG)
        if not first:
            self._may_go(session_id)
        body = self._read_held(session_id, input_id)
        if box_unseen_ok:
            body = body.model_copy(update={"box_unseen_ok": True})
        item = self._take_item(session_id, input_id)
        try:
            if first:  # into its pane, always (`_send_first`)
                self.terminal.send(session_id, body)
            else:
                self.send_input(session_id, body)
        except (Conflict, NotSent):  # before anything was typed or sent
            self._put_back(session_id, input_id, item, ahead)
            raise
        except Exception:  # noqa: BLE001 - an input error may contain the text
            self._put_back(session_id, input_id, replace(item, deliver_after=False), ahead)
            raise Conflict("it could not be sent whole: look at the session before sending it again") from None
        self.drop_message(item.body)
        if not self.held(session_id):
            self.unseen.look(session_id, seen=True)  # nothing waits for its box any more
        if first:
            self.firsts.forget(session_id)
        else:
            self._clear_login_notice(session_id)

    def _may_go(self, session_id: str) -> None:
        """Conflict when a held message, not a first one, cannot be sent now though no dialog shows."""
        with self._held_lock:
            if session_id in self._held_login:
                raise Conflict(HELD_IN_LOGIN)
        if self._first_waiting(session_id) is not None:
            raise Conflict("its first message goes in first")
        if self._linker(session_id) is not None:
            if self.get(session_id).state != AgentState.IDLE or not self._takes_message(session_id):
                raise Conflict("it is at work: send it once it is idle")

    def _leave_login(self, session_id: str) -> bool:
        """Once a login ends: what was held during it waits for the owner, with a notice (it may have been meant for
        the login, or the login was none), but for a first message, which still goes by itself. Never discarded."""
        with self._held_lock:
            if session_id not in self._held_login:
                return False
            for item in self._held.get(session_id, {}).values():
                if not item.first:
                    item.deliver_after = False
            self._held_login.discard(session_id)
            self._login_dropped[session_id] = uuid4().hex
        self._keep_held(session_id)
        self.terminal.monitor.sessions_changed()
        return True

    def resolve_held(self, session_id: str, input_id: str, *, type_now: bool, box_unseen_ok: bool = False) -> None:
        """`box_unseen_ok`: a first message typed though its agent's input box is not seen (`SendInput`)."""
        with self._input_lock(session_id):
            with self._held_lock:
                waiting = self._held.get(session_id, {})
                item = waiting.get(input_id)
                ahead = list(waiting)[: list(waiting).index(input_id)] if item is not None else []
            if type_now and item is not None and item.first:
                self._send_held(session_id, input_id, box_unseen_ok)
                return
            if type_now:
                shown = self._input_screen(session_id, required=True, answers=True)
                if not shown_is_dialog(shown):
                    raise Conflict("there is no dialog to type into")
                session = self.get(session_id)
                if session.pending and session.pending.login:
                    self._mark_login(session_id)
                with self._held_lock:
                    if session_id in self._held_login:
                        raise Conflict(HELD_IN_LOGIN)
            body = self._read_held(session_id, input_id) if type_now else None
            item = self._take_item(session_id, input_id)
            if not self.held(session_id):
                self.unseen.look(session_id, seen=True)  # nothing waits for its box any more
            if body is not None:
                try:
                    self._type_into_dialog(session_id, body)
                except AgentEnded:  # before anything was typed
                    self._put_back(session_id, input_id, item, ahead)
                    raise
                except Conflict:  # some of it may be there: theirs to send again or cancel, never by itself
                    self._put_back(session_id, input_id, replace(item, deliver_after=False), ahead)
                    raise Conflict(NOT_TYPED) from None
                self._clear_login_notice(session_id)
            self.drop_message(item.body)

    def _type_into_dialog(self, session_id: str, body: SendInput) -> None:
        try:
            self.send_input(session_id, body, into_dialog=True)
        except AgentEnded:
            raise
        except Exception:  # noqa: BLE001 - an input error may contain the text
            raise Conflict("could not type into the dialog") from None

    def deliver_held(self) -> None:
        """Only release text explicitly held for a safe dialog. After a login the whole queue waits for the owner."""
        with self._held_lock:
            waiting = list(self._held)
        self._look_failed.intersection_update(waiting)
        for session_id in waiting:
            lock = self._input_lock(session_id)
            if not lock.acquire(blocking=False):
                continue  # typed into now, for seconds perhaps (`ApprovalService`): looked at again at the next tick
            try:
                self._deliver_session_input(session_id)
            except Exception as exc:  # noqa: BLE001 - one whose tmux gave no answer holds up no other: at the next tick
                if session_id not in self._look_failed:  # said once, until a look at it succeeds
                    logger.warning("what is held for %s could not be looked at: %s", session_id, type(exc).__name__)
                self._look_failed.add(session_id)
            else:
                self._look_failed.discard(session_id)
            finally:
                lock.release()

    def _deliver_session_input(self, session_id: str) -> None:
        session = self.find(session_id)
        if session is None or session.archived_at:
            self.forget_input(session_id)
            return
        if (
            session.interrupted_at or session.terminal_closed
        ):  # kept for the owner (`input_ended`), and for its archived view's notice
            self._require_owner(session_id, first_too=True)
            return
        if (key := self._first_waiting(session_id)) is not None:
            self._deliver_first(session, key)  # what waits behind it goes at a later look
            return
        if self._linker(session_id) is not None:
            if session.state == AgentState.IDLE and self._takes_message(session_id):  # one turn per message
                if (key := self._next_automatic(session_id)) is not None:
                    self._deliver_linked(session_id, key)
            return
        if session.pending and session.pending.login:
            self._mark_login(session_id)
        elif self._at_prompt(session):
            runtime = self._dialog_runtime(session)
            if runtime is None or session.matched_rule not in runtime.deliver_after:
                self._require_owner(session_id)
        while True:
            try:
                shown = self._input_screen(session_id, required=True)
            except Conflict:
                return
            if shown and shown.login:
                return
            if self._leave_login(session_id):
                return
            automatic = self._next_automatic(session_id)
            if automatic is None or shown_is_dialog(shown) or self._at_prompt(session):
                return
            # Only ever a reason to wait on, so that it is not taken out and put back at every look: `send` itself
            # reads the box again right before it types.
            if self._waits_unseen(session_id, automatic):
                self._note_box(session_id, seen=False)
                return
            if self._has_pictures(session_id, automatic) and not self.terminal.runs(self.local.record(session_id)):
                return  # its agent ended, though its box may show still: its pictures are not read at every look
            if (body := self._read_waiting(session_id, automatic)) is None:
                return
            item = self._take_item(session_id, automatic)
            try:
                self.send_input(session_id, body, sender=Sender.HELD)
            except (AgentEnded, BoxNotKnown) as exc:  # before anything was typed: it goes on waiting
                self._put_back(session_id, automatic, item)
                self._note_box(session_id, seen=not isinstance(exc, BoxNotKnown))
                return
            except Exception:  # noqa: BLE001 - a paste may have landed; never retry it blindly
                logger.warning("a held message to %s could not be sent", session_id)
                # Back first, for the owner to send or drop: never lost unsaid.
                self._put_back(session_id, automatic, replace(item, deliver_after=False))
                return
            self.drop_message(item.body)
            self._note_box(session_id, seen=True)
            self._clear_login_notice(session_id)

    def _next_automatic(self, session_id: str) -> str | None:
        """The first message held that goes in by itself; one that waits for the owner never does."""
        with self._held_lock:
            return next((key for key, item in self._held.get(session_id, {}).items() if item.deliver_after), None)

    def _has_pictures(self, session_id: str, key: str) -> bool:
        with self._held_lock:
            item = self._held.get(session_id, {}).get(key)
        return item is not None and bool(item.body.pictures)

    def _waits_unseen(self, session_id: str, key: str) -> bool:
        with self._held_lock:
            item = self._held.get(session_id, {}).get(key)
        if item is None or self.source_of(session_id) is not None or parse_slash(item.body.text or "") is not None:
            return False
        return self.terminal.box_state(session_id, wait=False) is BoxState.NOT_KNOWN

    def held(self, session_id: str) -> int:
        with self._held_lock:
            return len(self._held.get(session_id, {}))

    def _linker(self, session_id: str) -> Linker | None:
        """Its pane's link to its agent's own server, when it is up (`sessions/linking.py`)."""
        linker = self.local.linker
        return linker if linker is not None and linker.linked(session_id) else None

    def _takes_message(self, session_id: str) -> bool:
        linker = self.local.linker
        return linker is None or linker.takes_message(session_id)

    def _expecting(self, session_id: str, expected: str | None) -> None:
        """The early look, by what is known now: RequestChanged when the owner answered a request (`expected`,
        `PendingAction.request_id`) that is not the one waiting. Of a pane here the one that counts is made on the
        screen read for the key (`ApprovalService`), also of whether anything waits at all."""
        pending = self.get(session_id).pending
        if pending is not None or self.source_of(session_id) is not None:
            check_expected(pending, expected)

    def approve(
        self, session_id: str, option: str | None, answers: Answers | None = None, expected: str | None = None,
        typed: Typed | None = None, *, restricted: bool = False,
    ) -> ApprovalResult:  # fmt: skip
        """`restricted`: an agent's. The owner's answer counts as their words (auto-approve and team trust do not come
        through here)."""
        said = self._approve(session_id, option, answers, expected, typed, restricted)
        if not restricted:
            self.local.owner_words.tapped(session_id)
        return said

    def _approve(
        self, session_id: str, option: str | None, answers: Answers | None, expected: str | None,
        typed: Typed | None, restricted: bool,
    ) -> ApprovalResult:  # fmt: skip
        if typed is not None and expected is None:  # wherever the session runs: words fit only what they answer
            raise Invalid("a typed answer needs the request it is for (`expected`)")
        if (
            (answers is not None or typed is not None)
            and (starts := self.local.fresh_starts) is not None
            and starts.phase(session_id)
        ):
            raise Conflict(UNDER_WAY)  # answers may hold words typed in; a choice is a key in its dialog, let through
        source = self.source_of(session_id)
        if source is None and (linker := self._linker(session_id)) and linker.answers_for(session_id):
            # Its server holds the request: answered there, as it lists it now (gone, or another: Conflict).
            picked = linker.approve(session_id, option, answers, expected, typed)
            return ApprovalResult(session_id=session_id, state=AgentState.BUSY, option=picked)
        self._expecting(session_id, expected)
        if source is None:
            with self._input_lock(session_id):
                if self.held(session_id):
                    self._observe_held_login(session_id)
                return self.approvals.approve(
                    session_id, option, answers=answers, typed=typed, expected=expected, restricted=restricted
                )
        if restricted and isinstance(source, PaneInputSource):
            state, picked = source.restricted_approve(session_id, option, answers, expected, typed)
        else:
            state, picked = source.approve(session_id, option, answers, expected, typed)
        return ApprovalResult(session_id=session_id, state=state, option=picked)

    def fresh_start(
        self,
        session_id: str,
        check_only: bool,
        message: str | None = None,
        *,
        prompt: str = "",
        sender: str | None = None,
        box_unseen_ok: bool = False,
    ) -> FreshStartMessage:
        """Blocking. Starts it fresh (`sessions/fresh_start.py`), or with `check_only` says what its handover would be;
        Conflict (why) when it cannot now. `box_unseen_ok`: the owner's word to do it though its input box is not
        seen; never a teammate's. `message`: the handover with its role filled in (a hub's, to its node);
        None: this daemon's setting, with the role this daemon knows."""
        session = self.get(session_id)
        if session.archived_at:
            raise Conflict("this session is archived")
        if message is None:
            message = with_role(self.fresh_start_message(), session.team_role)
            if not self.has_playbook(session.project):
                message = without_playbook(message)
            if prompt:
                message += "\n" + prompt
        asked = self.fresh_clock()  # before a node is: its answer can be long in coming, its start typed meanwhile
        source = self.source_of(session_id)
        if source is not None:
            if not isinstance(source, FreshStarting):
                raise Conflict("this session cannot start fresh from muxtower")
            try:
                said = source.fresh_start(session_id, message, check_only, box_unseen_ok)
            except Unavailable as exc:
                # The node may have typed the command before its reply was lost.
                if not check_only and not isinstance(exc, NotSent):
                    self.fresh_sender(session_id, sender, asked)
                raise
        elif (starts := self.local.fresh_starts) is None:
            raise Conflict("this session cannot start fresh from muxtower")
        else:
            go = starts.preview if check_only else starts.start
            said = go(session_id, message, box_unseen_ok)
        if not check_only:  # only now: a refused request leaves the requester of the one under way
            self.fresh_sender(session_id, sender, asked)
        return FreshStartMessage(session_id=session_id, message=said)

    def interrupt(self, session_id: str) -> AgentState:
        """Stops what it is doing (`Capabilities.interrupt`): its source's own way (`Interruptible`: an API call,
        a node's daemon), else its runtime's `interrupt` steps typed into its pane. Its state when asked; only one
        working is sent anything (idempotent): idle, or waiting on the owner (a prompt Escape would deny), not."""
        session = self.get(session_id)
        if session.archived_at:
            raise Conflict("this session is archived")
        if not session.capabilities.interrupt:
            raise Conflict("this session cannot be interrupted from muxtower")
        source = self.source_of(session_id)
        if source is not None:
            if not isinstance(source, Interruptible):
                raise Conflict("this session cannot be interrupted from muxtower")
            return source.interrupt(session_id)
        if (linker := self._linker(session_id)) is not None:
            linker.interrupt(session_id)  # its server's abort, of the session (or subagent) at work, if any
            return session.state
        if session.state != AgentState.BUSY:  # idle, or waiting on the owner: Escape there would deny the prompt
            return session.state
        runtime = self.local.runtimes.get(session.runtime)
        steps = runtime.config.interrupt if runtime else []
        if not steps:
            raise Conflict("this session cannot be interrupted from muxtower")
        record = self.local.record(session_id)
        with self._input_lock(session_id):
            current = self.get(session_id)
            if current.state != AgentState.BUSY or current.pending is not None or current.needs_attention:
                return current.state
            self.local.require_pane(record)
            send_steps(self.local.tmux, record.pane, steps)
        return session.state

    def owners_prompt(self, session_id: str) -> str | None:
        """Why what is up there is only the owner's to answer, never an agent's (MCP approve, send_message): a trust
        prompt (`needs_trust`: a folder, an MCP server, hooks to review), a sign-in screen (a rule's `login`: how to
        sign in, the code; or a CLI's sign-in in a terminal of its own, `Session.login_terminal`), or a dialog that
        cannot be told (`RuleConfig.unnamed`), which may be either. As it was last read, or as its screen reads now.

        One exception: a question that the agent's own hook or server reports is known, though its screen alone reads as
        a catch-all (Claude Code's with boxes to tick): an agent may answer it. Only a question: a permission, a plan, a
        trust prompt or a sign-in over a screen that cannot be told stays the owner's, whoever reports it."""
        session = self.get(session_id)
        if session.state == AgentState.NEEDS_TRUST:
            return TRUST_PROMPT
        if session.login_terminal or (session.pending and session.pending.login):
            return SIGN_IN
        runtime = self._dialog_runtime(session)
        if runtime is None:
            return None
        told = session.state == AgentState.NEEDS_ANSWER and bool(session.pending and session.pending.questions)
        try:
            text = self.screen(session_id, 0).text
        except (NotFound, Conflict, Unavailable):  # unread: as it was last read
            return UNNAMED if not told and runtime.cannot_name(session.matched_rule) else None
        shown = runtime.classify(text)
        if shown.state == AgentState.NEEDS_TRUST:
            return TRUST_PROMPT
        if shown.login:
            return SIGN_IN
        return UNNAMED if not told and runtime.cannot_name(shown.rule) else None

    def deny(self, session_id: str, expected: str | None = None, *, by_owner: bool = False) -> ApprovalResult:
        """`by_owner`: from a device of theirs, not an agent's: it counts as their words."""
        asked = self.find(session_id)
        result = self._deny(session_id, expected, by_owner)
        if by_owner:
            self.local.owner_words.tapped(session_id)
        if asked is not None and self._quits_when_declined(asked):
            try:
                self.declined(asked)
            except Exception:  # denied all the same: only what it would tell later is lost
                logger.exception("after denying %s", session_id)
        return result

    def _quits_when_declined(self, asked: Session) -> bool:
        """Whether saying no to what it asked can end it (`notify/ended.py`): a trust prompt, or a dialog whose
        no is its own keys (`deny`: quitting). A tool's permission declined never ends it, nor does a no that sent
        nothing (`PendingAction.can_deny`)."""
        if asked.pending is not None and asked.pending.can_deny is False:
            return False
        if asked.state == AgentState.NEEDS_TRUST:
            return True
        runtime = self.local.runtimes.get(asked.runtime)
        return bool(runtime and runtime.has_own_deny(asked.matched_rule))

    def _deny(self, session_id: str, expected: str | None, by_owner: bool) -> ApprovalResult:
        source = self.source_of(session_id)
        if source is None and (linker := self._linker(session_id)) and linker.answers_for(session_id):
            linker.deny(session_id, expected)
            return ApprovalResult(session_id=session_id, state=AgentState.BUSY, option=None)
        self._expecting(session_id, expected)
        if source is None:
            with self._input_lock(session_id):
                if self.held(session_id):
                    self._observe_held_login(session_id)
                return self.approvals.deny(session_id, expected)
        state = self._source_denies(source, session_id, expected, by_owner)
        return ApprovalResult(session_id=session_id, state=state, option=None)

    def _source_denies(
        self, source: SessionSourcePort, session_id: str, expected: str | None, by_owner: bool
    ) -> AgentState:
        return source.deny(session_id, expected)
