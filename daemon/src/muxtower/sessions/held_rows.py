"""A held row remains a SendInput. An older daemon cannot resolve its synthetic attachment, even on manual Send."""

import json
from datetime import UTC, datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from muxtower.errors import Conflict
from muxtower.sessions.held import HeldMessage
from muxtower.sessions.held_pictures import NAME
from muxtower.terminal.models import MAX_IMAGES, SendInput

RESERVED = "pictures:"
PREFIX = RESERVED + "v1:"


class _Marker(BaseModel):
    """An uncertain send keeps its time even through an older daemon rewriting the row as an owner-held message."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    pictures: list[str] = Field(max_length=MAX_IMAGES)
    attachments: list[str] = Field(max_length=MAX_IMAGES)
    uncertain_at: datetime | None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if any(entry.startswith(RESERVED) for entry in self.attachments):
            raise ValueError("nested held picture marker")
        if not self.pictures and self.uncertain_at is None:
            raise ValueError("empty held picture marker")
        if any(not NAME.fullmatch(name) for name in self.pictures):
            raise ValueError("invalid held picture name")
        if self.uncertain_at is not None and self.uncertain_at.utcoffset() != UTC.utcoffset(None):
            raise ValueError("expected UTC for a held retry")
        return self


def message_of(body: SendInput) -> tuple[HeldMessage, datetime | None]:
    pictures: tuple[str, ...]
    attachments, pictures, at = body.attachments, (), None
    if len(attachments) == 1 and attachments[0].startswith(PREFIX):
        marker = _Marker.model_validate_json(attachments[0].removeprefix(PREFIX))
        if marker.pictures and body.images:
            raise ValueError("a held picture has two representations")
        attachments, pictures, at = marker.attachments, tuple(marker.pictures), marker.uncertain_at
    elif any(entry.startswith(RESERVED) for entry in attachments):
        # Unversioned invalid ids from old clients still fail closed. Never sweep an unknown version's files.
        if any(entry.startswith(RESERVED + "v") for entry in attachments):
            raise ValueError("unknown or misplaced held picture marker")
        pictures = ("",)
    return HeldMessage(
        text=body.text or "", enter=body.enter, dialog_rule=body.dialog_rule, after_error=body.after_error,
        attachments=tuple(attachments), pictures=pictures, copies=tuple(body.images),
    ), at  # fmt: skip


def sent_as(body: SendInput) -> HeldMessage:
    if any(entry.startswith(RESERVED) for entry in body.attachments):
        raise Conflict("no such file uploaded for this session")
    return message_of(body)[0]


def row_of(message: HeldMessage, uncertain_at: datetime | None = None) -> str:
    attachments = list(message.attachments)
    if (message.pictures and message.pictures != ("",)) or uncertain_at is not None:
        marker = _Marker(pictures=list(message.pictures), attachments=attachments, uncertain_at=uncertain_at)
        attachments = [PREFIX + marker.model_dump_json()]
    return json.dumps({
        "text": message.text, "enter": message.enter, "dialog_rule": message.dialog_rule,
        "after_error": message.after_error, "images": [image.model_dump() for image in message.copies],
        "attachments": attachments,
    })  # fmt: skip
