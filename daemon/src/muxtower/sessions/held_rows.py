"""A held row remains a SendInput. An older daemon cannot resolve its synthetic attachment, even on manual Send."""

import json
import re
from datetime import UTC, datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from muxtower.errors import Conflict
from muxtower.sessions.held import RESERVED, HeldMessage
from muxtower.sessions.held_pictures import NAME
from muxtower.terminal.models import MAX_IMAGES, SendInput

VERSION = "v1:"
ROW_ID = re.compile(r"[0-9a-f]{32}")


class _Marker(BaseModel):
    """An uncertain send keeps its time even through an older daemon rewriting the row as an owner-held message."""

    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    pictures: list[str] = Field(max_length=MAX_IMAGES)
    attachments: list[str] = Field(max_length=MAX_IMAGES)
    uncertain_at: datetime | None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if not self.pictures and self.uncertain_at is None:
            raise ValueError("empty held picture marker")
        if any(not NAME.fullmatch(name) for name in self.pictures):
            raise ValueError("invalid held picture name")
        if self.uncertain_at is not None and self.uncertain_at.utcoffset() != UTC.utcoffset(None):
            raise ValueError("expected UTC for a held retry")
        return self


def message_of(body: SendInput, key: str | None = None) -> tuple[HeldMessage, datetime | None]:
    # Only the daemon knew this id when it wrote the row. An old arbitrary attachment id, even marker-shaped,
    # stays an attachment. An older daemon rewrites both the id and the body unchanged.
    prefix = f"{RESERVED}{key}:"
    bound = [entry for entry in body.attachments if entry.startswith(prefix)]
    pictures: tuple[str, ...] = ()
    attachments, at = body.attachments, None
    if key and ROW_ID.fullmatch(key) and bound:
        if len(attachments) != 1 or not bound[0].startswith(prefix + VERSION):
            raise ValueError("unknown or misplaced held picture marker")
        marker = _Marker.model_validate_json(bound[0].removeprefix(prefix + VERSION))
        if marker.pictures and body.images:
            raise ValueError("a held picture has two representations")
        attachments, pictures, at = marker.attachments, tuple(marker.pictures), marker.uncertain_at
    return HeldMessage(
        text=body.text or "", enter=body.enter, dialog_rule=body.dialog_rule, after_error=body.after_error,
        attachments=tuple(attachments), pictures=pictures, copies=tuple(body.images),
    ), at  # fmt: skip


def sent_as(body: SendInput) -> HeldMessage:
    if any(entry.startswith(RESERVED) for entry in body.attachments):
        raise Conflict("no such file uploaded for this session")
    return message_of(body)[0]


def row_of(message: HeldMessage, key: str, uncertain_at: datetime | None = None) -> str:
    attachments = list(message.attachments)
    if message.pictures or uncertain_at is not None:
        marker = _Marker(pictures=list(message.pictures), attachments=attachments, uncertain_at=uncertain_at)
        attachments = [f"{RESERVED}{key}:{VERSION}{marker.model_dump_json()}"]
    return json.dumps({
        "text": message.text, "enter": message.enter, "dialog_rule": message.dialog_rule,
        "after_error": message.after_error, "images": [image.model_dump() for image in message.copies],
        "attachments": attachments,
    })  # fmt: skip
