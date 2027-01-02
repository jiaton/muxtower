import re
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field, model_validator

# tmux key names a client may send: optional C-/M-/S- modifiers + a single char or a named key.
KEY_RE = re.compile(
    r"^(?:[CMS]-)*(?:[A-Za-z0-9]|Enter|Escape|Tab|BTab|Space|BSpace|DC|IC|Up|Down|Left|Right|Home|End"
    r"|PageUp|PageDown|PPage|NPage|F[1-9]|F1[0-2])$"
)


class Screen(BaseModel):
    session_id: str
    text: str = Field(description="current screen, plain text")
    ansi: str | None = Field(description="screen with colors and scrollback, when requested")


MAX_TEXT = 20_000
HEAD_ROOM = 2_000  # for the line that says who a task is from, its sender's name and role in it
MAX_IMAGES = 4
MAX_IMAGE_BASE64 = 7_000_000  # ~5 MB of image; the app sends them scaled down, a few hundred KB each
NO_PICTURES = "this session can't take pictures yet: nothing was sent"  # one whose messages carry text only


class ImageInput(BaseModel):
    media_type: Literal["image/png", "image/jpeg", "image/gif", "image/webp"]
    data: str = Field(max_length=MAX_IMAGE_BASE64, description="the image, base64")


class Sender(Enum):
    """Whose words are typed, which decides what becomes of them while the agent's input box is not seen."""

    OWNER = "owner"  # sent now, from a device: refused with the reason, and sent all the same if they say so
    HELD = "held"  # the owner's, sent before and held since: goes on waiting
    TEAM = "team"  # a teammate's, a watch's events: waits, its sender told why
    MUXTOWER = "muxtower"  # its own (a fresh start's command and handover, a rename): waits


class SendInput(BaseModel):
    """Either literal `text` (optionally followed by Enter) or one tmux `key` name. A message (`text`) may
    carry `images` where the session takes them (`capabilities.images`)."""

    text: str | None = Field(default=None, max_length=MAX_TEXT)
    key: str | None = None
    enter: bool = False
    dialog_rule: str | None = Field(default=None, description="type text only if this dialog rule still matches")
    after_error: bool | None = Field(
        default=None,
        description="a held message let through to a session whose last turn failed: typed only while its input box "
        "shows for certain, empty, with no dialog up. Without it such a session is sent none",
    )
    box_unseen_ok: bool | None = Field(
        default=None,
        description="the owner's word to type it though the agent's input box cannot be seen (409, code "
        "`input_box_not_known`): it could join a draft, or run as a command. Not a way past a box that holds text",
    )
    images: list[ImageInput] = Field(default_factory=list, max_length=MAX_IMAGES)
    attachments: list[str] = Field(
        default_factory=list, max_length=MAX_IMAGES,
        description="files uploaded for this message (POST …/attachments), by id: each pasted as its path, ahead of "
        "the words, after any images",
    )  # fmt: skip

    @model_validator(mode="after")
    def _one_of(self) -> "SendInput":
        if (self.text is None) == (self.key is None):
            raise ValueError("send exactly one of text or key")
        if self.dialog_rule is not None and self.text is None:
            raise ValueError("a dialog rule goes with text")
        if (self.images or self.attachments) and self.text is None:
            raise ValueError("images and files go with a message (text)")
        if self.key is not None and not KEY_RE.match(self.key):
            raise ValueError(f"unsupported key {self.key!r}")
        return self


class HeadedInput(SendInput):
    """A text muxtower itself has put a head on: what was written may fill `MAX_TEXT`, the head comes on top. Between a
    hub and its nodes too (`nodes/protocol.py` HEADED_SINCE), never a client's."""

    text: str | None = Field(default=None, max_length=MAX_TEXT + HEAD_ROOM)


class Resize(BaseModel):
    cols: int = Field(ge=20, le=500)
    rows: int = Field(ge=5, le=300)
