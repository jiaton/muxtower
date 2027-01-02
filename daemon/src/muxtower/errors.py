"""Domain errors. Services raise these; app.py maps them to HTTP status codes."""

from datetime import datetime
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, Field

from muxtower.security.models import Mark


class ConflictCode(StrEnum):
    AGENT_LOGIN_MISSING = "agent_login_missing"
    AGENT_LOGIN_EXPIRED = "agent_login_expired"
    AGENT_LOGIN_UNREADABLE = "agent_login_unreadable"
    ACCOUNT_UNAVAILABLE = "account_unavailable"
    ACCOUNT_MISMATCH = "account_mismatch"
    RECOVERY_INCOMPLETE = "recovery_incomplete"
    INPUT_BOX_TAKEN = "input_box_taken"
    INPUT_DISABLED = "input_disabled"
    INPUT_BOX_NOT_KNOWN = "input_box_not_known"
    INPUT_BOX_SHELL = "input_box_shell"
    DIRECTORY_MISSING = "directory_missing"
    TERMINAL_SERVER_MISSING = "terminal_server_missing"
    OWNER_WROTE = "owner_wrote"  # within the hour, in a session about to start fresh: asked first
    LIMIT_CHANGED = "limit_changed"  # a tap on a card of a usage limit that is no longer true: read the list again
    NOTHING_TO_CLEAR = "nothing_to_clear"  # a fresh start of a session nobody has used yet: it is as fresh as can be
    MODE_GONE = "mode_gone"  # the permission mode asked for: the agent installed there no longer has it
    FILES_ELSEWHERE = "files_elsewhere"  # on the disk of another machine than this one
    REQUEST_CHANGED = "request_changed"  # an answer that names a request which is not the one waiting (any more)


class LoginConflict(BaseModel):
    runtime: str
    account_id: str | None
    machine: str
    login_command: str


class ConflictDetail(BaseModel):
    detail: str
    code: ConflictCode | None = None
    login: LoginConflict | None = None


class RecoveryFailure(BaseModel):
    session_id: str
    error: ConflictDetail


class RecoveryConflict(BaseModel):
    started: list[str]
    failures: list[RecoveryFailure]


class ConflictResponse(ConflictDetail):
    recovery: RecoveryConflict | None = None
    session_id: str | None = Field(default=None, description="of `owner_wrote`: the session")
    owner_wrote_at: AwareDatetime | None = Field(
        default=None,
        description="of `owner_wrote`: when the owner last wrote there, or with `only_activity` the session's last "
        "activity. Sent back as the very text it is, it confirms",
    )
    only_activity: bool | None = Field(
        default=None,
        description='of `owner_wrote`: true where its machine does not keep the owner\'s words: say "was last active", '
        'not "you wrote"',
    )


class NotFound(Exception):
    pass


class Invalid(Exception):
    pass


class Conflict(Exception):
    def __init__(self, detail: str, *, code: ConflictCode | None = None, login: LoginConflict | None = None) -> None:
        super().__init__(detail)
        self.response = ConflictResponse(detail=detail)
        if code is not None:
            self.response.code = code
        if login is not None:
            self.response.login = login


class OwnerWrote(Conflict):
    """The owner wrote in this session a moment ago, and it would be cleared: nothing is done until they confirm."""

    def __init__(self, detail: str, session_id: str, at: datetime, only_activity: bool) -> None:
        super().__init__(detail, code=ConflictCode.OWNER_WROTE)
        self.response.session_id, self.response.owner_wrote_at = session_id, at
        self.response.only_activity = only_activity


class Forbidden(Exception):
    def __init__(self, detail: str = "", mark: Mark | None = None) -> None:
        super().__init__(detail)
        self.mark = mark  # what the 403 means to the incident count (`security/middleware.py`)


class Unauthorized(Exception):
    """A credential was presented and is wrong. The only domain error that answers 401, so fail2ban-style
    log watchers can treat 401/403 as "someone is guessing" (see README > Security model). `mark` says which
    credential, or why it is no guess (`security/middleware.py`); none counts as `other`."""

    def __init__(self, detail: str = "", mark: Mark | None = None) -> None:
        super().__init__(detail)
        self.mark = mark


class TooManyRequests(Exception):
    def __init__(self, detail: str = "too many requests", *, retry_after: int | None = None) -> None:
        super().__init__(detail)
        self.retry_after = retry_after  # seconds, sent as Retry-After when known


class TooLarge(Exception):
    """A body past what the daemon takes (413)."""


class Gone(Exception):
    """What was asked for was there and is no longer (a file a conversation showed, since deleted): 410."""


class NotMedia(Exception):
    """A file that is not an image or a video by its content, whatever its name says (415)."""


class Unavailable(Exception):
    """A service the daemon depends on (outside tmux) failed or could not be reached."""


class NotSent(Unavailable):
    """Unavailable before anything was asked (a node's link to its hub was down): nothing was done there."""


class EnterWithheld(Exception):
    """Typed into an agent's input box, its Enter not pressed: the box did not show that line alone. No Conflict, which
    says that nothing was typed (`nothing_typed`) and would have it typed again."""


class MaybeTyped(Exception):
    """A message asked for again by its key (`sessions/typed_keys.py`), whose typing was begun before and never ended:
    nothing is typed now, and nobody knows whether it went in then."""


class HubOutdated(NotSent):
    """This node's hub is there, and too old for what was asked: trying again changes nothing until it is updated."""


class LoginExpired(Unavailable):
    """The Claude login on the daemon's machine is missing or no longer works: only logging in again there
    (`claude /login`) brings it back."""


def nothing_typed(exc: Exception) -> bool:
    """Of a message that failed to go in: refused before its first key. Anything else (a node that did not answer, tmux
    failing on the way) leaves it open. Not for a `restricted` send, whose "Enter was withheld" (`terminal/service.py`)
    is a Conflict after typing: a timer's run never goes that way."""
    return isinstance(exc, Conflict | NotFound | Invalid | Forbidden | TooLarge | NotSent)


# The status each domain error answers with (serving.py adds an adapter's own, such as tmux's).
# 503, not 502: Cloudflare (a tunnel) swaps an origin's 502 for its own page, and the reason is lost.
STATUSES: tuple[tuple[type[Exception], int], ...] = (
    (NotFound, 404), (Invalid, 400), (Conflict, 409), (Forbidden, 403), (Unauthorized, 401),
    (TooManyRequests, 429), (TooLarge, 413), (Gone, 410), (NotMedia, 415), (Unavailable, 503),
)  # fmt: skip


def status_of(error: Exception) -> int:
    """The status a request failing with `error` answers: 500 for one that is not a domain error."""
    return next((status for kind, status in STATUSES if isinstance(error, kind)), 500)


class KeysSent(Conflict):
    """Refused after keys had gone to the dialog: who presses for the owner (auto-approve, team trust) never tries
    again, as after a plain Conflict, before any key."""


class BoxTaken(Conflict):
    """The agent's input box holds text (a draft, a message not sent): nothing is typed after it. Its code crosses
    a node's link, where the class does not (`ConflictCode.INPUT_BOX_TAKEN`)."""

    def __init__(self, detail: str, code: ConflictCode = ConflictCode.INPUT_BOX_TAKEN) -> None:
        super().__init__(detail, code=code)


class BoxInShell(BoxTaken):
    """The agent's input box is in shell mode, empty or not (`BoxState.SHELL`): what is typed there runs as a command.
    A box taken in every way but the words, so its code is its own."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail, ConflictCode.INPUT_BOX_SHELL)


def nothing_to_clear(exc: Exception) -> bool:
    return isinstance(exc, Conflict) and exc.response.code is ConflictCode.NOTHING_TO_CLEAR


def box_taken(exc: Exception) -> bool:
    """Also one in shell mode (`box_in_shell`)."""
    return box_in_shell(exc) or (isinstance(exc, Conflict) and exc.response.code is ConflictCode.INPUT_BOX_TAKEN)


def box_in_shell(exc: Exception) -> bool:
    return isinstance(exc, Conflict) and exc.response.code is ConflictCode.INPUT_BOX_SHELL


class InputDisabled(Conflict):
    """The agent's input box shows and takes no message now (`Runtime.input_disabled`): nothing is typed into it. Told
    across a node's link by its code, as `BoxTaken`."""

    def __init__(self) -> None:
        super().__init__("the agent's input box takes no messages now", code=ConflictCode.INPUT_DISABLED)


NOT_SEEN = (
    "its input box cannot be seen now (its terminal may show another view, or a draft taller than the "
    "screen)"  # why, as far as is known: none of these can be told from the others
)


SHOWS_DIALOG = "it shows a dialog: answer that first"


class BoxNotKnown(Conflict):
    """The agent's input box is not seen, so what it holds is not known (`BoxState.NOT_KNOWN`): nothing is typed at
    it unseen. Told across a node's link by its code, as `BoxTaken`."""

    def __init__(self, then: str = "nothing was typed") -> None:
        super().__init__(f"{NOT_SEEN}: {then}", code=ConflictCode.INPUT_BOX_NOT_KNOWN)


class AgentEnded(Conflict):
    """The pane's process has ended, or its terminal closed: nothing was typed into it, so what was to be is kept."""

    def __init__(self, why: str = "its agent has ended: nothing was typed") -> None:
        super().__init__(why)


def input_disabled(exc: Exception) -> bool:
    return isinstance(exc, Conflict) and exc.response.code is ConflictCode.INPUT_DISABLED


def box_not_known(exc: Exception) -> bool:
    return isinstance(exc, Conflict) and exc.response.code is ConflictCode.INPUT_BOX_NOT_KNOWN
