"""An image or a video a node's session shows (`sessions/media_reading.py`): read on that node, by the hub over the
link in pieces of the link's `media` method (`step`: stat, read with offset and length), so no frame is large (the
link's pings must keep getting through) and neither side holds a video whole."""

import base64
from typing import TYPE_CHECKING, Any, Protocol

from muxtower.errors import Conflict, Gone, Invalid, NotFound, NotMedia
from muxtower.nodes.shared import READ_BYTES
from muxtower.sessions.etag import peer_tag
from muxtower.sessions.images import ImageFile, typed
from muxtower.sessions.media import IMAGE_TYPES, VIDEO_TYPES, MediaInfo
from muxtower.sessions.media_reading import MediaAsk, MediaReading

if TYPE_CHECKING:
    from muxtower.nodes.source import NodeSource


def media_step(directory: MediaReading, session_id: str, params: dict[str, Any]) -> Any:
    """Node side: one step the hub asks for."""
    ask = MediaAsk.of(params)
    step = params.get("step")
    # Separate steps prevent an older peer ignoring the identifier and serving the wrong item.
    if step in ("identified-stat", "identified-read"):
        if ask.inline_id is None:
            raise Invalid("missing inline image identifier")
        step = step.removeprefix("identified-")
    match step:
        case "stat":
            info = directory.media_info(session_id, ask)
            return {"size": info.size, "media_type": info.media_type, "tag": info.tag}
        case "read":
            offset, length = int(params.get("offset") or 0), min(int(params.get("length") or 0), READ_BYTES)
            return {"data": base64.b64encode(directory.read_media(session_id, ask, offset, length)).decode()}
    raise Invalid(f"unknown media step {params.get('step')!r}")


class NodeFiles(Protocol):
    """The files a node's sessions show, asked for by the session's id here."""

    def image(self, session_id: str, path: str) -> ImageFile: ...
    def media_step(self, session_id: str, params: dict[str, Any]) -> Any: ...


class ArchivedFiles:
    """`NodeFiles` of the sessions archived on `node`, which it answers for by id for as long as it keeps them. Asked
    by the node's name: its list leaves out the older ones (`archive.hide_after_days`)."""

    def __init__(self, nodes: "NodeSource", node: str) -> None:
        self.nodes = nodes
        self.node = node

    def image(self, session_id: str, path: str) -> ImageFile:
        return typed(base64.b64decode(self._ask(session_id, "image", {"path": path})["data"]))

    def media_step(self, session_id: str, params: dict[str, Any]) -> Any:
        return self._ask(session_id, "media", params)

    def _ask(self, session_id: str, method: str, params: dict[str, Any]) -> Any:
        if self.node not in self.nodes.nodes.all():
            raise Conflict(f"{self.node} is no longer a node of this hub")
        local = session_id.removeprefix(f"{self.node}~")  # a Remote Control session has the same id there
        try:
            return self.nodes.call(self.node, method, {"session_id": local, **params})
        except NotFound as exc:
            raise Gone(f"{self.node} no longer has it") from exc


def node_stat(nodes: NodeFiles, session_id: str, ask: MediaAsk) -> MediaInfo:
    """Hub side: what the node's session shows there."""
    try:
        found = nodes.media_step(
            session_id, {"step": "identified-stat" if ask.inline_id is not None else "stat", **ask.params()}
        )
    except Invalid as exc:  # a node older than this: "unknown method", so it serves none
        raise NotFound("the node cannot serve this image or video: update it") from exc
    if found["media_type"] not in IMAGE_TYPES | VIDEO_TYPES:
        raise NotMedia("not an image or a video")
    return MediaInfo(int(found["size"]), found["media_type"], peer_tag(found.get("tag")))


def node_read(nodes: NodeFiles, session_id: str, ask: MediaAsk, offset: int, length: int) -> bytes:
    """Hub side: up to `length` bytes from `offset`, asked for in pieces of at most READ_BYTES."""
    params = {
        "step": "identified-read" if ask.inline_id is not None else "read",
        **ask.params(),
        "offset": offset,
        "length": min(length, READ_BYTES),
    }
    return base64.b64decode(nodes.media_step(session_id, params)["data"])
