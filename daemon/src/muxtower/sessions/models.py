"""API schemas for sessions (what clients see)."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationError, computed_field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState, Option, PendingQuestion, Queue
from muxtower.sessions.images import is_video, shown_images, shown_media
from muxtower.sessions.name_rules import SessionName
from muxtower.sessions.ports import SessionSource
from muxtower.shared.models import SharedFile
from muxtower.teams.heads import read_head
from muxtower.terminal.models import MAX_IMAGES, MAX_TEXT, ImageInput
from muxtower.tokens.models import SessionContext


class StateSource(StrEnum):
    HOOK = "hook"  # structured event from the agent
    SCREEN = "screen"  # a screen rule matched
    DEFAULT = "default"  # nothing matched; the runtime's default state
    # reported by the agent's own controller protocol (Remote Control, a Codex thread, a linked server)
    REMOTE = "remote"
    # The screen's, once a hook's "working" no turn end followed was dropped (`busy_stale_seconds`); or idle after
    # the owner stopped a turn, as a linked server said: no finished turn either way
    STALE_HOOK = "stale_hook"


class NotifyLevel(StrEnum):
    """Which push notifications a session sends, as the owner set it."""

    ALL = "all"  # when it needs the owner, and when it finishes a turn
    NEEDS = "needs"  # when it needs the owner: a prompt, or a finished turn whose summary asks for them
    OFF = "off"  # none


class TriggerAsk(BaseModel):
    """A trigger this session's agent made, waiting for the owner's approval (`triggers/`)."""

    id: str
    name: str
    instruction: str | None = Field(default=None, description="what its events ask the agent to do")


# What an agent does about its usage limit, as its computer sees it.
LimitWait = Literal["looking", "waits", "none", "cancelled", "stopped", "stale"]


class TurnError(BaseModel):
    """Why a session's last turn failed; it stands until a later turn."""

    kind: ErrorKind = Field(
        description="login_required: signed out there. subscription: its plan or account does not allow it. "
        "usage_limit: used up until it resets (`resets_at`, where said). rate_limited, connection: passes by itself. "
        "unknown: `detail` says what the agent said"
    )
    since: datetime = Field(description="when that turn failed")
    signed_in_at: datetime | None = Field(
        default=None,
        description="login_required: when its sign-in changed since, so it may work again; null: not known",
    )
    prompt: str | None = Field(
        default=None,
        description="a digest of the prompt whose turn failed, by which a task's sender is told; null: not known",
    )
    wait: LimitWait | None = Field(
        default=None,
        description="usage_limit: whether its agent goes on by itself once the limit is over. looking: its screen is "
        "being read, for 10 seconds at most. waits: it says so, for `wait_until`. none: it does not. cancelled: it "
        "did, and was stopped before. stopped, stale: it says itself that it will not, or could not. null: not told "
        "(an older muxtower there, or an agent that has no such thing)",
    )
    wait_until: datetime | None = Field(
        default=None, description="waits, stale: when its agent said it goes on; null: every other"
    )

    @field_validator("kind", mode="before")
    @classmethod
    def _known(cls, kind: object) -> object:
        """A newer node's kind reads as unknown: never a session refused whole."""
        return kind if not isinstance(kind, str) or kind in set(ErrorKind) else ErrorKind.UNKNOWN

    @field_validator("wait", mode="before")
    @classmethod
    def _known_wait(cls, wait: object) -> object:
        """A newer node's word reads as not told."""
        return wait if wait in get_args(LimitWait) else None

    @model_validator(mode="after")
    def _has_a_time(self) -> "TurnError":
        """A wait without a time would never be over, and one without a zone cannot be told from now."""
        until = self.wait_until
        if self.wait not in ("waits", "stale"):
            self.wait_until = None
        elif until is None or until.tzinfo is None:
            self.wait = self.wait_until = None
        return self


# What the owner can do about it: have it resumed at `at`, or now, or cancel what was set.
ResumeTap = Literal["at", "now", "cancel"]
# What keeps a resume from its session, or kept it.
ResumeWhy = Literal["draft", "menu", "unseen", "held", "running", "late", "unsent"]


class Continues(BaseModel):
    """A turn that failed on a usage limit and goes on: by itself, or resumed by muxtower after the owner's tap. The
    hub's word, never a node's."""

    state: Literal["waits", "over", "offered", "typing", "blocked", "not_known"] = Field(
        description="waits: it goes on by itself at `at`, nothing is asked of the owner. over: 10 minutes after `at` "
        "no turn was seen to begin, or its agent said it could not: it needs the owner. By muxtower only: offered: it "
        "does not go on by itself, and can be resumed (`taps`). typing: the line that resumes it is on its way. "
        "blocked: its time has come and something stands in the way (`why`): it needs the owner. not_known: the line "
        "may have gone in or not, and it is never typed again: it needs the owner. One not known here: show the "
        "session as with no `continues`"
    )
    by: Literal["agent", "muxtower"] = Field(
        description="who makes it go on: its agent by itself, or muxtower, which the owner asked to (offered: can "
        "ask). One not known here: as for `state`"
    )
    at: datetime = Field(description="when it goes on, or was to; offered: when its limit resets")
    unseen: bool = Field(
        default=False, description="over, and its computer is offline: it may have gone on there or not"
    )
    holds: bool = Field(default=False, description="something waits to go in: POST /retry sends it at once")
    why: ResumeWhy | None = Field(
        default=None,
        description="blocked: what stands in the way (draft: unsent text in its input box. menu: it asks something "
        "there. unseen: its input box is not showing. held: a message of the owner's waits for them to send or drop "
        "it. running: an agent its agent started may still run, and could ask for a permission as the line goes in: "
        "`now` resumes it all the same); over: late = its time was more than 12 hours ago, so nothing was typed. "
        "unsent = the line was typed there and not sent, and its input box was not seen empty since. In any other "
        "state too, with `now` in `taps`: running, to be said before that tap. null: nothing to say. One not known "
        "here: show its state without a reason",
    )
    taps: list[ResumeTap] = Field(
        default_factory=list,
        description="what the owner can be offered now: at: resume it at `at`. now: resume it now. cancel: what was "
        "set. Offer no other, and leave out one not known here",
    )
    failed_since: datetime | None = Field(
        default=None, description="the failure it is about, sent back with a tap; null: nothing to tap"
    )

    @field_validator("why", mode="before")
    @classmethod
    def _known_why(cls, why: object) -> object:
        """A newer muxtower's reason costs only the reason: the state stands."""
        return why if why in get_args(ResumeWhy) else None

    @field_validator("taps", mode="before")
    @classmethod
    def _known_taps(cls, taps: object) -> object:
        """A newer muxtower's tap is left out: nobody here could make it."""
        return [tap for tap in taps if tap in get_args(ResumeTap)] if isinstance(taps, list) else []


# Said after the options where words tell of them (agents, the concierge, listen), with `PendingAction.more_choices`.
MORE_CHOICES = "(more on its screen)"


class PendingAction(BaseModel):
    """What the agent is waiting for. tool_name/detail come from hooks, else the screen; options from the screen."""

    state: AgentState
    tool_name: str | None = None
    detail: str | None = None
    detail_left_out: int | None = Field(
        default=None,
        description="how many characters of the request are left out at the end of `detail` (its first 4000 are there, "
        "then `…`): the whole is on its screen. null: none, or not known (read off the screen, a linked agent's), or "
        "from a node older than this field; a `detail` that ends in `…` may then be cut too",
    )
    detail_is_notice: bool | None = Field(
        default=None,
        description="true: `detail` is only the agent's notice that it waits (`Claude needs your permission`), no tool "
        "call was heard: what it asks for is not known here, and is on its screen. null: it is what is asked, or from "
        "a node older than this field",
    )
    options: list[Option] = Field(default_factory=list)
    recommended: str | None = Field(default=None, description="option key approve picks when none is given")
    questions: list[PendingQuestion] = Field(
        default_factory=list,
        description="a multiple-choice prompt's questions, when known: answer them all at once with `answers`",
    )
    kind: str | None = Field(
        default=None,
        description="peer_message: a message from another agent session, held for the owner (`detail` is "
        "the message, `sender` who sent it); approve with its Deliver or Deny option, there is no default. "
        "dialog: a dialog of the agent's known only as one (`detail` its title). panel: the agent's own panel the "
        "owner opened (its settings, status, usage), asking nothing: the state is the agent's, nothing needs the "
        "owner, no options; deny closes it (Esc), and what is typed waits until it closes",
    )
    sender: str | None = Field(default=None, description="peer_message: who sent it, as the dialog says")
    note: str | None = Field(
        default=None,
        description="why muxtower did not answer it for the owner, where it could have (team trust: a folder of the "
        "team's own repository, `teamtrust/`)",
    )
    resets_at: datetime | None = Field(
        default=None,
        description="a usage limit the agent shows: when it lifts, as its screen says (read in that machine's local "
        "time); null: not said",
    )
    error: TurnError | None = Field(
        default=None, description="state error: why its last turn failed. null from a node older than this field"
    )
    takes_text: bool | None = Field(default=None, description="the dialog has a focused text field")
    login: bool | None = Field(default=None, description="the dialog belongs to an authentication flow")
    more_choices: bool | None = Field(
        default=None,
        description="true: the agent's list goes on beyond `options`, or could not be read whole (then `options` is "
        "empty): the rest is on its screen. None is recommended then, and approve without an option is refused (409). "
        "null: not known to, or from a node older than this field",
    )
    can_deny: bool | None = Field(
        default=None,
        description="false: no key muxtower could send says no to it (deny sends nothing): offer no Deny; one of its "
        "`options` may be a no, else it is told so in its terminal. null: deny answers it, or not known, or from a "
        "node older than this field",
    )
    can_skip: bool | None = Field(
        default=None,
        description="true: a held message that waits for the owner can go in its place: send it with `skip_question`, "
        "this prompt's `request_id`. null: it cannot be skipped so, or from a node older than this field",
    )
    request_id: str | None = Field(
        default=None,
        description="the id of this request (its agent's server's own, or made of what it asks: the same call asked "
        "twice has one): send it back as `expected` with approve or deny, which then answer it only if it is still the "
        "one waiting (else 409 `request_changed`, and nothing was pressed). null: nothing waits for an answer",
    )

    @model_validator(mode="after")
    def _options_only_when_asked(self) -> "PendingAction":
        """Choices only while something asks (a permission, a question, trust, a plan): an error or any other state
        has none, whatever built it (a screen rule, a hook, a node, a source), so nothing can type a stray line
        (an echoed prompt read as a menu) back into the agent."""
        if self.options and self.state not in APPROVABLE_STATES:
            self.options = []
            self.recommended = None
            self.more_choices = None
        return self


class Listing(StrEnum):
    """How a session is listed (`Session.listing`): the one place this is decided."""

    LISTED = "listed"  # in the lists: it runs, or waits to be started again
    HIDDEN = "hidden"  # the owner hid it: out of the lists, still there
    ARCHIVED = "archived"  # ended and kept: the app's Archived


class Placement(BaseModel):
    """Where the owner says a session runs, over what its source reports; empty fields are not placed."""

    machine: str | None = Field(default=None, max_length=80, description="a machine, as the lists name it")
    folder: str | None = Field(default=None, max_length=500, description="a folder: a path, ~ for home")


class DetectedFolder(BaseModel):
    folder: str | None = Field(description="the folder its log names, to place it there; null when none")


class TurnSummary(BaseModel):
    """A short account of the latest turn, written by the agent's platform (Remote Control) or by us."""

    status: str | None = Field(default=None, description="e.g. completed, working, blocked")
    detail: str | None = Field(default=None, description="one line: where the work stands")
    recent: str | None = Field(default=None, description="one or two sentences: what just happened")
    needs: str | None = Field(default=None, description="what the agent needs from the owner, if anything")
    noteworthy: bool = False


class SessionRole(StrEnum):
    CONCIERGE = "concierge"  # the owner's assistant: talk to it, it talks to the others


class FreshStartPhase(StrEnum):
    CLEARING = "clearing"
    HANDING_OVER = "handing_over"


class FreshStartMessage(BaseModel):
    """What a fresh start tells the session once its conversation is empty, as it will be sent."""

    session_id: str
    message: str


class Capabilities(BaseModel):
    """What a client may offer for this session (sources differ)."""

    screen: bool = Field(description="a terminal screen can be shown (GET /screen)")
    conversation: bool = Field(description="structured conversation items exist (GET /conversation)")
    keys: list[str] = Field(description="tmux key names input accepts; empty = any")
    resize: bool
    terminate: bool = Field(description="it can be stopped (DELETE); for an archived one: deleted from the archive")
    rename: bool
    archive: bool = Field(default=False, description="it can be archived: ended, and kept to read (POST /archive)")
    archive_ends: bool = Field(
        default=True,
        description="archiving ends it; false: it runs where muxtower cannot end it (Claude's desktop app), and "
        "archiving it only hides it here (`sessions/endable.py`)",
    )
    place: bool = Field(
        default=False, description="where it runs can be set by the owner or detected from its log (/placement)"
    )
    images: bool = Field(default=False, description="a message to it may carry images (SendInput.images)")
    holds_dialog_input: bool = Field(
        default=False,
        description="a message sent while a choice dialog shows is held until it closes (input answers 202, "
        "`held_inputs`); for a runtime that sends text into its dialogs, true only while one that holds it shows",
    )
    bang_commands: bool = Field(default=False, description="its prompt runs a line starting with ! as a shell command")
    shell_prefixes: list[str] = Field(
        default_factory=list,
        description="what its prompt runs as a shell command when input starts with it (`!`): muxtower refuses "
        "such text from anyone but the owner",
    )
    submit_checked: bool = Field(
        default=False,
        description="a message typed into it is confirmed as submitted (its runtime's `[submit]`): one whose Enter "
        "was not taken is said in `unsent`; false (an older daemon too): nothing tells, only its conversation does",
    )
    left_backgrounds: bool = Field(
        default=False, description="the Left key at its empty prompt moves the conversation to the background"
    )
    digits_pick: bool = Field(
        default=False,
        description="its dialogs pick an option by its number (its runtime's `[approve] digits_pick`): a digit sent "
        "as a key while one shows answers it; false (an older daemon too): digits are not offered as keys",
    )
    headless: bool = Field(
        default=False,
        description="it runs without a terminal, started by muxtower in the agent's own app-server (its source says)",
    )
    archive_ends_agent_history: bool = Field(
        default=False,
        description="archiving archives the thread in the agent's own service (`runtime_label`), which ends it",
    )
    interrupt: bool = Field(
        default=False,
        description="what it is doing can be stopped (POST /interrupt): its source can, or its runtime says how",
    )
    fresh_start: bool = Field(
        default=False,
        description="it can start an empty conversation in place, told its role after (POST /fresh-start): its runtime "
        "has a clear command, it runs in a pane with hooks; false from a daemon before this field",
    )
    linked_thread: bool = Field(
        default=False,
        description="with `remote_id`: the link is a thread of the agent's own shared server (messages go there, "
        "archiving closes only the pane), not Remote Control",
    )
    remote_control: bool | None = Field(
        default=None,
        description="it is (or its pane is also) a Claude Remote Control session: archiving ends it there too. "
        "null: not said (a daemon before this field: then `remote_id` without `linked_thread` meant it)",
    )
    resume: bool = Field(
        default=False,
        description="an archived session that can be started again with its conversation (POST /resume); when it "
        "cannot, `Session.resume_blocked` says why",
    )
    resumes_limit: bool = Field(
        default=False,
        description="once its usage limit is over, muxtower can type the line that resumes it, as its computer says: "
        "it can tell there that the input box is empty. What can be tapped is in `Session.continues`; false from a "
        "daemon before this field",
    )
    continue_terminal: bool = Field(
        default=False,
        description="a Remote Control session only (the Claude app's, claude.ai's) that can be continued in a "
        "muxtower terminal on its machine (POST /continue); when not now, `Session.continue_blocked` says why",
    )
    linked_files: bool = Field(
        default=False,
        description="a file its agent links in a reply can be opened (POST /items/{seq}/file): its folder is on the "
        "machine that runs it; false from a daemon before this field: such links are plain text",
    )
    side_chat: str | None = Field(
        default=None,
        description="Opaque current thread key for /side-chat, absent if unavailable",
    )
    side_chat_cost_note: bool | None = Field(
        default=None,
        description="a side question runs on this session's own account and reads its whole conversation, so the "
        "first one on a long conversation costs more: to say before asking. Absent: nothing to say",
    )


class ResumeBlock(BaseModel):
    """Why an archived session cannot be started again (`recovery/service.py`)."""

    code: Literal["transcript", "offline", "folder", "not_ours", "runtime"] = Field(
        description="transcript: its conversation is gone; offline: its machine is; folder: its folder is gone "
        "(another may be given: POST /resume with cwd); not_ours: muxtower never ran it (Claude's desktop app, "
        "Remote Control only); runtime: its agent cannot be resumed here"
    )
    reason: str = Field(description="said to the owner as it is")


class GitPlace(BaseModel):
    """Where a session's folder sits in git, read on the machine it runs on."""

    repo: str = Field(description="the repository's main folder, which its worktrees share")
    worktree: str = Field(description="the top folder of the worktree the session is in (`repo` for the main one)")
    branch: str | None = Field(default=None, description="null: detached")
    remote: str | None = Field(default=None, description="its origin as owner/repo")


class AlsoWriting(BaseModel):
    """Another session of this machine that wrote in the same git worktree lately (`writes/`)."""

    worktree: str
    session_id: str
    name: str
    files: list[str] = Field(description="written by both, relative to the worktree")


class HeldInputDelivery(StrEnum):
    AUTO = "auto"
    OWNER = "owner"


class HeldInputKind(StrEnum):
    DIALOG = "dialog"
    FIRST = "first"


class HeldPictureTrouble(StrEnum):
    MISSING = "missing"
    UNREADABLE = "unreadable"


class HeldInputView(BaseModel):
    id: str
    delivery: HeldInputDelivery
    kind: HeldInputKind = Field(
        default=HeldInputKind.DIALOG,
        description="`first`: its session's first message, which goes in by itself once the agent is ready, and which "
        "its Send (type-now) sends as any message; `dialog`: held for a dialog",
    )
    late: bool = Field(default=False, description="a first message whose agent is not ready after 2 minutes")
    box_unseen: bool = Field(
        default=False,
        description="it waits because its agent's input box cannot be seen (another view, a draft taller than the "
        "screen): it goes in by itself once the box shows, empty",
    )
    text: str | None = Field(
        default=None,
        description="its first line, cut short; null: no words in it (pictures), held through a login (it may be a "
        "code), or from a node older than this field",
    )
    picture_trouble: HeldPictureTrouble | None = Field(
        default=None,
        description="why it cannot go: `missing`: a picture of it is no longer on its machine, or is damaged (cancel "
        "it and send it again); `unreadable`: one cannot be read now, for a minute already (tried again by itself). "
        "It never goes without its pictures",
    )


class UnansweredPrompt(BaseModel):
    """The owner's last message, whose turn ended with no reply (Remote Control's log): sent again by Retry."""

    text: str
    at: datetime | None = None
    images: int = Field(default=0, description="pictures sent with it, which Retry does not send again")


class UnsentInput(BaseModel):
    """A message awaiting the owner's decision. POST …/unsent/{id}/send acts on it and DELETE dismisses it."""

    id: str
    at: datetime
    linked_retry: bool | None = Field(
        default=None,
        description="True when a linked send may have arrived and retrying sends the whole message again. "
        "False when the message remains in the terminal input box and Send presses Enter alone. "
        "Older daemons omit this distinction.",
    )


class Session(BaseModel):
    id: str
    name: str
    runtime: str
    runtime_label: str | None = Field(
        default=None,
        description="a display convenience: its runtime's label (RuntimeInfo.label, the source of truth), copied "
        "so a client needs no runtimes call; absent from an older daemon: show `runtime`",
    )
    runtime_icon: str | None = Field(
        default=None,
        description="its runtime's mark (RuntimeInfo.icon), copied like runtime_label: GET /v1/runtimes/icons/{id} "
        "on the daemon that listed it; none: a generic mark",
    )
    cwd: str = Field(description="the working directory as reported by the agent or its source, used for operations")
    folder_cwd: str | None = Field(
        default=None, description="the folder spelling for display and grouping, otherwise cwd"
    )
    source: SessionSource
    machine: str | None = Field(default=None, description="where it runs, as the owner named it")
    machine_label: str | None = Field(
        default=None,
        description="its machine's label (PATCH /v1/machines/{name}), shown in place of `machine`, which stays the "
        "key: filters, routing, ids. Null: show `machine`",
    )
    origin: str | None = Field(default=None, description="where it was started: cli, desktop_app, android…")
    tmux_socket: str | None = Field(default=None, description='tmux server: "default" or a -L socket name')
    tmux_session: str | None = None
    tmux_pane: str | None = Field(default=None, description="pane id, e.g. %12, for attaching to the exact pane")
    capabilities: Capabilities
    alt_screen: bool = Field(
        default=False,
        description="draws full screen (alternate screen): tmux keeps no scrollback, see the conversation",
    )
    terminal_attached: bool = Field(
        default=False,
        description="a terminal is attached to its tmux session, so someone may be watching it at its own size",
    )
    in_background: bool = Field(
        default=False,
        description="its agent moved the conversation to a background process of its own (Claude Code's ← on "
        "an empty prompt): it runs on there, its Remote Control session and transcript with it; its terminal "
        "shows Claude Code's agents view, where Enter opens it again",
    )
    terminal_closed: bool = Field(
        default=False,
        description="its terminal (tmux pane) is gone while its agent's process still runs: it is listed until that "
        "ends, its state as its hooks report it. It takes no message, key or answer, and cannot be started again; "
        "archiving it stops the running agent (SIGTERM, then SIGKILL)",
    )
    may_be_blocked: bool = Field(
        default=False,
        description="started again here by the background service, in a folder macOS may block to it (Documents, "
        "Desktop, Downloads, iCloud Drive): `muxtower run` in a terminal there has the terminal's access",
    )
    login_terminal: bool = Field(
        default=False,
        description="no agent runs in it, only its CLI's sign-in, which waits for the owner's code: nothing from an "
        "agent goes in there",
    )
    suggestion: str | None = Field(
        default=None,
        description="the prompt its agent suggests in its empty input line after a turn (Claude Code's faint "
        "one): sent as it is with POST …/suggestion; only while it waits at its prompt",
    )
    queue: Queue = Field(
        default=Queue.NONE,
        description="whether a message waits in its agent's queue while it works: `ready` goes in at once with "
        "POST …/send-now; `draft` first needs the terminal's input box cleared (it would be sent too); always "
        "`none` for an agent without such keys",
    )
    background_tasks: list[str] = Field(
        default_factory=list,
        description="what its agent still runs in the background, as its terminal says it: a count and a kind each "
        "(`1 shell`, `1 monitor`), four at most. Only to show: `state` says nothing of it. Empty when none is known, "
        "which is not to say that none runs",
    )
    held_inputs: list[HeldInputView] = Field(default_factory=list, description="the owner's messages held for a dialog")

    login_input_notice_id: str | None = Field(
        default=None, description="identifies the notice that messages held during a login were not sent"
    )
    held_not_sent: int = Field(
        default=0,
        description="an archived session's: how many of the owner's held messages (`held_inputs`) were waiting when "
        "it was archived, never sent (an archived session takes no input); 0 for one archived with none",
    )
    unsent: UnsentInput | None = Field(
        default=None,
        description="a message left in the terminal input box or a linked message whose delivery is uncertain",
    )
    unanswered: UnansweredPrompt | None = Field(
        default=None, description="its last turn ended with no reply to the owner's last message: that message"
    )
    fresh_start: FreshStartPhase | None = Field(
        default=None,
        description="a fresh start under way: its clear command typed, waiting for the new conversation (`clearing`), "
        "then for it to be ready for the handover (`handing_over`). Meanwhile nothing else is typed into it",
    )
    context: SessionContext | None = Field(
        default=None,
        description="how full its agent's context is (`GET …/usage` for the rest); null: unknown, or its runtime "
        "reads no usage, or its machine's muxtower is older",
    )
    role: SessionRole | None = None
    remote_id: str | None = Field(
        default=None,
        description="the controller session of this agent (Claude Code's Remote Control session, a Codex thread "
        "of the shared app-server), when it has one; listed once, under this id",
    )
    summary: TurnSummary | None = None
    reply_summary: str | None = Field(
        default=None, description="a few lines condensing last_message, once the hub has made them (long replies)"
    )
    unread: bool = Field(
        default=False, description="finished a turn (or has news) since the owner last looked, or marked unread"
    )
    finished_at: datetime | None = Field(default=None, description="when it last finished a turn")
    output_at: datetime | None = Field(
        default=None,
        description="when the agent last said or did something (a reply, a tool call, the end of a turn), where "
        "its source tells; unread is about output after the owner last looked, not about other events "
        "(updated_at moves with those too: a reconnect, a restart)",
    )
    owner_wrote_at: datetime | None = Field(
        default=None,
        description="when the owner last wrote to its agent, in muxtower, its terminal or elsewhere, by its machine's "
        "clock: a prompt that no head of muxtower's opens counts as theirs. Kept from when its muxtower began to (its "
        "last activity then); null: not kept there, so its last activity counts",
    )
    hidden: bool = Field(default=False, description="the owner hid it: kept out of the lists and done notifications")
    pinned: bool = Field(default=False, description="the owner pinned it: listed above the others")
    notify: NotifyLevel = Field(default=NotifyLevel.ALL, description="which push notifications it sends")
    auto_read: bool = Field(
        default=False,
        description="its finished turns never make it unread: marked read as each ends (what needs the owner "
        "still shows)",
    )
    placement: Placement | None = Field(
        default=None, description="where the owner placed it; `machine` and `cwd` already follow it"
    )
    archived_at: datetime | None = Field(
        default=None, description="when the owner archived it: it no longer runs, its conversation stays readable"
    )
    node: str | None = Field(
        default=None, description="the node (another daemon joined to this one) it is reached through"
    )
    resume_blocked: ResumeBlock | None = Field(
        default=None, description="an archived session that cannot be started again: why (`capabilities.resume`)"
    )
    continue_blocked: str | None = Field(
        default=None,
        description="why it cannot be continued in a terminal now (`capabilities.continue_terminal`); its "
        "transcript is checked only when asked (GET /continue)",
    )
    fork_of: str | None = Field(
        default=None, description="the session it was forked from, as listed here (a side chat's too)"
    )
    side_chat: bool = Field(
        default=False, description="something asked on the side of `fork_of` (Claude desktop's side chat)"
    )
    interrupted_at: datetime | None = Field(
        default=None, description="its machine restarted under it: kept to be resumed or removed (`/v1/recovery`)"
    )
    conversed_at: datetime | None = Field(
        default=None,
        description="when its own transcript first held a message to its agent, after it started: its agent got past "
        "its trust dialog (set only for a runtime with one; null: not seen, or a daemon from before)",
    )
    team_role: str | None = Field(default=None, description="what it is for in its team (free text; `teams/`)")
    team_note: str | None = Field(default=None, description="one more line about its team role")
    project: str | None = Field(
        default=None,
        description="its project, as its team record keeps it (`my_team` says the same): set by an agent or the "
        "owner, else worked out once from git when it was first seen (`project_auto`); null until then",
    )
    agent_name: str | None = Field(
        default=None, description="the name its agent gives it (Claude Code's title), offered when renaming"
    )
    project_auto: bool = Field(default=False, description="`project` was worked out by muxtower, not set")
    permission_mode: str | None = Field(default=None, description="the permission mode it was started in, if one")
    left_mode: bool = Field(
        default=False,
        description="its agent's hooks last said that it is no longer in `permission_mode`, the one it was started in; "
        "false when they do not tell",
    )
    project_anchor: str | None = Field(
        default=None,
        description="where its project sits in its device's folder tree: the main folder of the repository most "
        "of the project's sessions there run in, else their folder (`sessions/anchors.py`); null: at the top",
    )
    project_source: Literal["set", "git remote", "git root", "folder"] | None = Field(
        default=None,
        description="where `project` came from: set by an agent or the owner, or worked out from its git remote, "
        "its repository's folder, or (outside git) its folder; the lists place it by its folder in that last case",
    )
    also_writing: list[AlsoWriting] = Field(
        default_factory=list,
        description="other running sessions here that wrote files in the same worktree within the last minutes "
        "(file-editing tools only, not Bash): a hint, nothing is held back",
    )
    working_dir: str | None = Field(
        default=None,
        description="where the agent works now, when that is inside `cwd` and not it (where it started, which "
        "is where it is listed)",
    )
    git: GitPlace | None = Field(default=None, description="its folder's repository; null outside one, or elsewhere")
    on_host: bool = Field(default=False, description="its agent runs on the daemon that lists it")
    offline: bool = Field(
        default=False, description="its node is not connected: the last known view, read only until it is back"
    )
    account: str | None = Field(
        default=None, description='the account its agent runs as, as far as known (an email, or "API key")'
    )
    account_id: str | None = Field(default=None, description="machine-local CLI account ID; null uses Default")
    state: AgentState
    state_source: StateSource
    matched_rule: str | None
    needs_attention: bool
    pending: PendingAction | None
    continues: Continues | None = Field(
        default=None,
        description="its last turn failed on a usage limit, and its agent goes on by itself, or muxtower resumes it, "
        "or the owner can have it resumed (worked out by the hub). "
        "`state` stays error and `needs_attention` as it is; `needs_you` goes by this. null: nothing of the kind",
    )
    trigger_approvals: list[TriggerAsk] = Field(
        default_factory=list,
        description="triggers its agent made that wait for the owner's approval (listed by the hub): the session "
        "needs the owner while any does, as with `needs_attention`, though its agent is not held up by it",
    )
    last_message: str | None
    auto_approve: bool
    can_auto_approve: bool
    created_at: datetime
    updated_at: datetime

    @property
    def folder(self) -> str:
        return self.folder_cwd or self.cwd

    @field_validator("continues", mode="before")
    @classmethod
    def _known_continues(cls, value: object) -> object:
        """A newer muxtower's that says what this one does not know: as none, never a session refused whole."""
        try:
            return Continues.model_validate(value) if value is not None else None
        except ValidationError:
            return None

    @field_validator("held_inputs", mode="before")
    @classmethod
    def read_legacy_held_ids(cls, value: object) -> object:
        # Older snapshots may contain plain ids. Never infer that one can go automatically.
        if isinstance(value, list):
            return [
                {"id": item, "delivery": HeldInputDelivery.OWNER} if isinstance(item, str) else item for item in value
            ]
        return value

    @computed_field(  # type: ignore[prop-decorator]
        description="it waits for the owner: its agent is stopped on a prompt (`needs_attention`) and does not go "
        "on by itself and is not being resumed (`continues` waits, typing), or was to go on and has not (`continues` "
        "over, blocked, not_known), or a trigger its agent made waits for approval (`trigger_approvals`). What every "
        '"needs you" goes by'
    )
    @property
    def needs_you(self) -> bool:
        goes_on = self.continues.state if self.continues is not None else None
        # These count by themselves: `needs_attention` is false for a session whose computer is offline.
        if self.trigger_approvals or goes_on in ("over", "blocked", "not_known"):
            return True
        return self.needs_attention and goes_on not in ("waits", "typing")

    @property
    def on_prompt(self) -> bool:
        """Its agent is stopped on something that asks: text typed now may answer it. Not so after a failed turn, which
        needs the owner too, but at an agent that takes the next message."""
        return self.state != AgentState.ERROR and (self.needs_attention or self.pending is not None)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def listing(self) -> Listing:
        """How it is listed: archived wins over hidden (an archived session is never hidden)."""
        if self.archived_at:
            return Listing.ARCHIVED
        return Listing.HIDDEN if self.hidden else Listing.LISTED


class CreateSession(BaseModel):
    model_config = ConfigDict(extra="forbid")
    runtime: str
    resume: str | None = Field(default=None, description="native conversation ID to resume with its known account")
    account_id: str | None = Field(
        default=None, description="machine-local CLI account ID; absent or null uses Default or inherits on resume"
    )
    cwd: str | None = Field(
        default=None, description="its folder; none: the machine's default ([sessions] default_cwd)"
    )
    create_cwd: bool | None = Field(
        default=None,
        description="create `cwd` when it is missing (only under the machine's home or default folder), after asking "
        "the owner: without it the start is refused with `directory_missing`",
    )
    name: SessionName | None = None
    args: list[str] = Field(default_factory=list, description="extra arguments for the agent binary")
    prompt: str | None = Field(
        default=None, max_length=100_000,
        description="its first message, given after every option (`--`): any length, lines and characters",
    )  # fmt: skip
    images: list[ImageInput] = Field(
        default_factory=list, max_length=MAX_IMAGES,
        description="pictures for its first message, where the runtime takes them (`RuntimeInfo.first_images`, "
        "`first_images_headless`): the message is then held and typed in once the agent is ready "
        "(`Session.held_inputs`), and is at most as long as any message (`SendInput.text`)",
    )  # fmt: skip
    headless: bool = Field(
        default=False, description="run it without a terminal, where the runtime can (`RuntimeInfo.headless`)"
    )
    terminal_server: bool | None = Field(
        default=None,
        description="`muxtower run`'s, on a Mac: start it in the tmux server the owner's terminal started, which has "
        "the terminal's access to folders macOS may block to what this daemon starts. This daemon never starts that "
        "server: 409 `terminal_server_missing` when it sees none. With `cwd` in full (not checked: in one that is "
        "not there tmux starts the agent in the home folder, while the session names the folder asked for); not with "
        "`node`, `headless` or `create_cwd`",
    )
    node: str | None = Field(default=None, description="start it on this node instead of here (GET /v1/nodes)")
    permission_mode: str | None = Field(
        default=None,
        description='one of its runtime\'s `permission_modes`, or "agent" (its own settings); null: the configured '
        "default (`launch.<runtime>_mode`)",
    )
    model: str | None = Field(
        default=None,
        max_length=200,
        description='model id or alias for this session; "" or "agent" uses the agent\'s own default',
    )
    effort: str | None = Field(
        default=None,
        max_length=64,
        description='reasoning effort level for this session; "" or "agent" uses the agent\'s own default',
    )

    @model_validator(mode="after")
    def _message_fits(self) -> "CreateSession":
        if self.images and len(self.prompt or "") > MAX_TEXT:
            raise ValueError(f"a first message with pictures is at most {MAX_TEXT} characters")
        return self

    @model_validator(mode="after")
    def _terminal_server_is_here(self) -> "CreateSession":
        if self.terminal_server and (self.node or self.headless or self.create_cwd):
            raise ValueError("terminal_server goes with neither node, headless nor create_cwd")
        if self.terminal_server and not (self.cwd or "").startswith("/"):
            raise ValueError("terminal_server needs cwd, a path in full")
        return self


class HideSession(BaseModel):
    hidden: bool = True


class PinSession(BaseModel):
    pinned: bool = True


class SessionNotify(BaseModel):
    level: NotifyLevel


class AutoRead(BaseModel):
    auto_read: bool = Field(description="mark its finished turns read as they end")


class MarkRead(BaseModel):
    read: bool = Field(default=True, description="false marks it unread, to come back to")


class UpdateSession(BaseModel):
    name: SessionName | None = Field(default=None, min_length=1, max_length=80)
    auto_approve: bool | None = None


class ConversationItemKind(StrEnum):
    PROMPT = "prompt"  # what the owner (or another controller) sent
    REPLY = "reply"  # the agent's prose
    TOOL = "tool"  # a tool call, with a one-line detail
    APPROVAL = "approval"  # a permission prompt and how it ended
    QUESTION = "question"  # a question to the owner and how it ended
    RESULT = "result"  # the end of a turn
    NEXT_STEP = "next_step"  # the agent's closing recap, its question and replies to pick (Claude desktop)
    # what the agent thought (`thoughts.py`): `text` one short line of it; only for a client that asks for them
    THINKING = "thinking"
    SHARED = "shared"  # a file the agent shared with the owner (`share_file`): `shared`, its caption as `text`


class ItemStatus(StrEnum):
    RUNNING = "running"  # tool
    DONE = "done"  # tool, result
    ERROR = "error"  # tool, result
    PENDING = "pending"  # approval, question, next_step; prompt: sent, not taken in yet (held: Deliver)
    ALLOWED = "allowed"  # approval
    DENIED = "denied"  # approval
    ANSWERED = "answered"  # question; next_step: the owner wrote since
    DISMISSED = "dismissed"  # question
    CANCELLED = "cancelled"  # approval, question: withdrawn by the agent


class NextStepAction(BaseModel):
    label: str
    message: str = Field(description="sent as the owner's message when picked")


class MediaKind(StrEnum):
    IMAGE = "image"
    VIDEO = "video"


class MediaSource(StrEnum):
    FILE = "file"  # a file the conversation names: GET /v1/sessions/{id}/media?path=
    INLINE = "inline"  # an image inside a tool's result (no file): GET /v1/sessions/{id}/items/{seq}/media/{index}


class MediaRef(BaseModel):
    """An image or a video an item shows. The bytes are never in the conversation: each is fetched on its own."""

    source: MediaSource
    kind: MediaKind = Field(
        description="file: by its name (what it is, the content decides when served); inline: as the content says"
    )
    path: str | None = Field(
        default=None,
        description="file: as the conversation wrote it (absolute, ~/…, or relative to the session's folder); "
        "sent back as is",
    )
    inline_id: str | None = Field(
        default=None,
        description="When present, use the identified inline media route with this opaque ID, never the index alone.",
    )
    index: int | None = Field(default=None, description="inline: its place among the item's inline images, from 0")
    media_type: str | None = Field(default=None, description="inline: as the content says, e.g. image/png")


class TeamSenderKind(StrEnum):
    TEAMMATE = "teammate"  # a session's (or an agent's on a device token) send_task or send_message
    EVENT = "event"  # muxtower's own: a watched session's event, the concierge's
    TRIGGER = "trigger"  # a trigger's delivery


class TeamSender(BaseModel):
    """Who a prompt that is not the owner's own words is from: muxtower's own head on it (`teams/heads.py`),
    written by the daemon (from the sender's identity, the event, the trigger), never what the text says of
    itself."""

    via: Literal["task", "message"] = Field(
        description="send_task (a trigger's delivery too) or send_message (typed in at once: an event too)"
    )
    name: str = Field(
        description="the sending session's name, or the device an agent wrote with; an event: muxtower; a "
        "trigger: its name"
    )
    role: str | None = None
    session_id: str | None = Field(
        default=None, description="None: an agent on a device's token, an event or a trigger: not a session"
    )
    body_at: int = Field(description="where the words themselves start in the prompt's `text`, past the head")
    kind: TeamSenderKind = Field(
        default=TeamSenderKind.TEAMMATE,
        description="who it is: a teammate (session or device), muxtower's event, a trigger. Absent from a daemon "
        "before it: a teammate",
    )


class ConversationItem(BaseModel):
    """One normalized entry of a session's conversation. `seq` orders items; an item can be sent again
    with the same `seq` when its status changes (a tool finishing, a prompt being answered)."""

    seq: int
    at: datetime | None = None
    kind: ConversationItemKind
    text: str | None = None
    tool_name: str | None = None
    description: str | None = Field(
        default=None, description="a tool call's own one-line account of itself, when the agent gave one"
    )
    status: ItemStatus | None = None
    ask: str | None = Field(default=None, description="next_step: the question its actions answer")
    actions: list[NextStepAction] = Field(
        default_factory=list, description="next_step: replies to pick, each sent as the owner's message"
    )
    thought: str | None = Field(
        default=None,
        description="thinking: its id, for GET /v1/sessions/{id}/items/{seq}/thinking, which has all of it. `text` is "
        "its first line, cut short; while `status` is running, its latest",
    )
    images: list[str] = Field(
        default_factory=list,
        description="absolute paths of the images it shows, for GET /v1/sessions/{id}/image (older apps; `media` "
        "has them all)",
    )
    media: list[MediaRef] = Field(
        default_factory=list,
        description="the images and videos it shows: files it names (never a tool's input) and images inside a "
        "tool's result",
    )
    helper: bool | None = Field(
        default=None,
        description="reply: a helper's (subagent's) words, not the session's own agent's: its links to files are "
        "not opened",
    )
    shared: SharedFile | None = Field(
        default=None, description="shared: the file, for GET /v1/sessions/{id}/shared/{file_id}"
    )
    team: TeamSender | None = Field(
        default=None,
        description="prompt: not the owner's own words (a teammate's task or message, muxtower's event, a "
        "trigger's delivery), who it is from (muxtower's own head on it); None: the owner's own (typed, or their "
        "Inbox handing an item over). The agent's items after it, until the next prompt, are that sender's turn",
    )

    @model_validator(mode="after")
    def _team(self) -> "ConversationItem":
        if self.kind == ConversationItemKind.PROMPT and self.team is None and (head := read_head(self.text)):
            self.team = TeamSender(
                via=head.via,
                name=head.name,
                role=head.role,
                session_id=head.session_id,
                body_at=head.body_at,
                kind=TeamSenderKind(head.kind),
            )
        return self

    @model_validator(mode="after")
    def _images(self) -> "ConversationItem":
        if not self.images:
            self.images = shown_images(self.kind, self.tool_name, self.text)
        if not self.media:
            self.media = [
                MediaRef(source=MediaSource.FILE, kind=MediaKind.VIDEO if is_video(p) else MediaKind.IMAGE, path=p)
                for p in shown_media(self.kind, self.tool_name, self.text)
            ]
        return self


class Conversation(BaseModel):
    session_id: str
    items: list[ConversationItem]
    latest_seq: int
    thread: str | None = Field(
        default=None,
        description="which of the agent's conversations the items are of, where it starts new ones (Claude Code: on "
        "/clear, a new transcript): items of another one replace all shown (their seqs are their own, from its start)",
    )
    numbering: str | None = Field(
        default=None,
        description="which run of numbers the items' seqs are of, where one conversation can be numbered again (kept "
        "in memory and rebuilt after a restart, or a long transcript read from its end): a seq means another item "
        "under another numbering; null: not known to change",
    )
    # Beside the items, for `with_thoughts` alone: neither sent nor in the contract.
    thoughts: SkipJsonSchema[list[ConversationItem]] = Field(default_factory=list, exclude=True)

    def with_thoughts(self) -> "Conversation":
        """As a client that asks for them gets it: the thoughts among the items, in order."""
        items = sorted([*self.items, *self.thoughts], key=lambda i: i.seq)
        return self.model_copy(update={"items": items, "thoughts": []})


@dataclass(frozen=True)
class ConversationNews:
    """What the bus carries on `conversation:<session id>`, from every source: new or changed items, the thread they
    are of (`Conversation.thread`; None where the source names none) and the run of numbers their seqs are of
    (`Conversation.numbering`; None where it is not known to change, or nobody said). Thoughts among them are set
    apart (`thoughts`), whoever publishes them: only who looks for them there sees any."""

    items: list[ConversationItem]
    thread: str | None = None
    numbering: str | None = None
    thoughts: list[ConversationItem] = field(init=False)

    def __post_init__(self) -> None:
        thinking = ConversationItemKind.THINKING
        object.__setattr__(self, "thoughts", [i for i in self.items if i.kind == thinking])
        object.__setattr__(self, "items", [i for i in self.items if i.kind != thinking])


class InterruptResult(BaseModel):
    session_id: str
    state: AgentState = Field(description="its state when asked: idle (nothing ran) is no error, nothing was sent")
