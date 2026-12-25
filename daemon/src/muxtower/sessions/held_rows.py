"""A held message as its row has it (`held_repository.py`): the JSON of a `SendInput`, which older versions read."""

import json

from muxtower.attachments.store import ID
from muxtower.errors import Conflict
from muxtower.sessions.held import HeldMessage
from muxtower.terminal.models import SendInput

# A message with pictures names their files in one made-up entry of its body's `attachments`, its own attachments in
# the same one: "pictures:<name>,<name>,<attachment>". A daemon from before the files knows no such attachment: it
# refuses to send the message rather than send its words alone, and writes the entry back as it is.
PICTURES = "pictures:"


def message_of(body: SendInput) -> HeldMessage:
    """`body` as a row has it."""
    attachments, pictures = body.attachments, []
    if len(attachments) == 1 and attachments[0].startswith(PICTURES):
        named = attachments[0].removeprefix(PICTURES).split(",")
        attachments = [name for name in named if ID.match(name)]
        pictures = [name for name in named if not ID.match(name)]  # one that names nothing here: said to be missing
    return HeldMessage(
        text=body.text or "", enter=body.enter, dialog_rule=body.dialog_rule, after_error=body.after_error,
        attachments=tuple(attachments), pictures=tuple(pictures), copies=tuple(body.images),
    )  # fmt: skip


def sent_as(body: SendInput) -> HeldMessage:
    """`body` as a client sent it, its pictures still copies. Conflict for an attachment that would be read back as
    something else: only a row names pictures so."""
    if any(entry.startswith(PICTURES) for entry in body.attachments):
        raise Conflict("no such file uploaded for this session")
    return message_of(body)


def row_of(message: HeldMessage) -> str:
    attachments = list(message.attachments)
    if message.pictures:
        attachments = [PICTURES + ",".join((*message.pictures, *message.attachments))]
    return json.dumps({
        "text": message.text, "enter": message.enter, "dialog_rule": message.dialog_rule,
        "after_error": message.after_error, "images": [image.model_dump() for image in message.copies],
        "attachments": attachments,
    })  # fmt: skip
