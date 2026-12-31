"""A file a node's session linked in a reply (`sessions/linked_files.py`): read on that node, by the hub over the
link in pieces of the link's `linked_file` method (`step`: stat, read), so no frame is large and neither side holds the
whole file. The node finds the link and opens the file by itself at every step: the hub names a link, never a path."""

import base64
import binascii
import posixpath
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError

from muxtower.errors import Conflict, Invalid
from muxtower.nodes.shared import READ_BYTES
from muxtower.sessions.etag import peer_tag
from muxtower.sessions.file_links import showable
from muxtower.sessions.linked_files import LinkAsk, LinkedFile, LinkedFileKind, LinkedReader
from muxtower.sessions.media import IMAGE_TYPES, VIDEO_TYPES

Step = Callable[[dict[str, Any]], Any]  # one step asked of the node
NONSENSE = "its machine's answer about the file makes no sense"
TYPED = {LinkedFileKind.IMAGE: IMAGE_TYPES, LinkedFileKind.VIDEO: VIDEO_TYPES}


def linked_file_step(reader: LinkedReader, session_id: str, params: dict[str, Any]) -> Any:
    """Node side: one step the hub asks for."""
    seq, link = params.get("seq"), params.get("link")
    if type(seq) is not int or not isinstance(link, str):
        raise Invalid("a linked file is asked for by its reply and its link")
    ask = LinkAsk(seq, link)
    match params.get("step"):
        case "stat":
            return reader.linked_file(session_id, ask).model_dump(mode="json")
        case "read":
            tag, offset, length = params.get("tag"), params.get("offset"), params.get("length")
            if not isinstance(tag, str) or type(offset) is not int or type(length) is not int:
                raise Invalid("a piece is asked for by its tag, offset and length")
            data = reader.read_linked(session_id, ask, tag, offset, min(length, READ_BYTES))
            return {"data": base64.b64encode(data).decode()}
    raise Invalid(f"unknown linked file step {params.get('step')!r}")


def node_stat(step: Step, ask: LinkAsk) -> LinkedFile:
    """Hub side: what the node says the file is, once it is a file it can be."""
    try:
        found = LinkedFile.model_validate(step({"step": "stat", "seq": ask.seq, "link": ask.link}))
    except ValidationError:
        raise Conflict(NONSENSE) from None
    typed = found.media_type in TYPED[found.kind] if found.kind in TYPED else found.media_type is None
    named = found.path.startswith("/") and showable(found.path) and found.name == posixpath.basename(found.path)
    if not (typed and named and found.name and peer_tag(found.tag)):
        raise Conflict(NONSENSE)
    return found


def node_read(step: Step, ask: LinkAsk, tag: str, offset: int, length: int) -> bytes:
    """Hub side: up to `length` bytes from `offset`, asked for in pieces of at most READ_BYTES."""
    length = min(length, READ_BYTES)
    params = {"step": "read", "seq": ask.seq, "link": ask.link, "tag": tag, "offset": offset, "length": length}
    answer = step(params)
    try:
        data = base64.b64decode(answer["data"], validate=True)
    except (TypeError, KeyError, ValueError, binascii.Error):
        raise Conflict(NONSENSE) from None
    if len(data) > length:
        raise Conflict(NONSENSE)
    return data
