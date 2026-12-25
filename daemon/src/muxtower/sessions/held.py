"""The owner's held messages (`SessionDirectory.send_or_hold`), as kept: each session's in their order, with what
else they carry. The directory holds them in memory and writes a session's whole state here after each change, and
reads them all back at start, before anything sends (`load_held`)."""

from collections.abc import Hashable
from dataclasses import dataclass, field
from typing import Protocol

from muxtower.sessions.models import HeldPictureTrouble, UnsentInput
from muxtower.terminal.models import ImageInput

RESERVED = "pictures:"


@dataclass(frozen=True)
class HeldMessage:
    """What the owner sent, as held: `SendInput` but for its pictures, which are only named. A type of its own, so that
    its words cannot be sent without them: only `held_pictures.whole` makes it a `SendInput` again. The owner's word to
    type it at an input box that cannot be seen (`box_unseen_ok`) was for that moment's screen: not kept, its later Send
    asks again."""

    text: str
    enter: bool = False
    dialog_rule: str | None = None
    after_error: bool | None = None
    attachments: tuple[str, ...] = ()
    pictures: tuple[str, ...] = ()  # its files' names (`HeldPictures`)
    copies: tuple[ImageInput, ...] = field(default=(), repr=False)  # the pictures themselves: in a row from before
    # the files, until it is next written

    @property
    def unresolved(self) -> bool:
        """An older client could give an arbitrary string instead of an upload id, even a marker lookalike."""
        return any(entry.startswith(RESERVED) for entry in self.attachments)


@dataclass
class HeldInput:
    body: HeldMessage
    deliver_after: bool  # goes in by itself once the dialog is gone; False: waits for the owner
    first: bool = False  # its session's first message: goes in once its agent is ready (`first_message.py`)
    trouble: HeldPictureTrouble | None = field(default=None, compare=False)  # of its pictures, as last tried
    unread_since: float | None = field(default=None, compare=False)  # its pictures could not be read (monotonic)


Retry = tuple[UnsentInput, HeldMessage]


@dataclass
class HeldState:
    """One session's held input. Empty: nothing kept for it."""

    items: list[tuple[str, HeldInput]] = field(default_factory=list)
    login: bool = False  # held during a login: once it ends it waits for the owner, with a notice (never typed into it)
    login_notice: str | None = None
    retries: list[Retry] = field(default_factory=list)  # first is the one shown, only it can be answered

    @property
    def empty(self) -> bool:
        return not self.items and not self.login and self.login_notice is None and not self.retries

    @property
    def pictures(self) -> set[str]:
        """The files it names."""
        messages = [item.body for _, item in self.items] + [body for _, body in self.retries]
        return {name for message in messages for name in message.pictures}


def held_mark(state: HeldState) -> Hashable:
    """What tells one kept state from another without comparing the messages themselves: a message keeps its id
    for as long as it is held, its body unchanged but for copies of pictures put into files."""
    retries = tuple((u.id, u.at, body.pictures, bool(body.copies)) for u, body in state.retries)
    return (
        tuple((key, item.deliver_after, item.first, bool(item.body.copies)) for key, item in state.items),
        state.login,
        state.login_notice,
        retries,
    )


class HeldInputStore(Protocol):
    def load(self) -> dict[str, HeldState]: ...

    def save(self, session_id: str, state: HeldState) -> None:
        """Replaces what is kept of the session (empty: deletes it)."""
