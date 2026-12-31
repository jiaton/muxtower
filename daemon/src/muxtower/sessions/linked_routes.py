"""A file an agent linked in its reply, for the owner to read or keep (`linked_reading.py`): first what it is, then its
content. Both by POST, so that neither its link nor its path is in an address, and so in a proxy's log. Only for a
device: the `muxtower` command, which agents can run, is refused.

Whatever the file is, it is sent as bytes to save, never as a page to show: the app draws it."""

import asyncio
from collections.abc import AsyncIterator
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Path, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from muxtower.auth.deps import OwnerDevice
from muxtower.auth.routes import Audit
from muxtower.errors import STATUSES, Conflict, TooLarge
from muxtower.sessions.file_links import LINK_CHARS
from muxtower.sessions.linked_files import CHANGED, LinkAsk, LinkedFile
from muxtower.sessions.media import SAFE_HEADERS
from muxtower.sessions.routes import Directory
from muxtower.shared.models import DOWNLOAD_TYPE
from muxtower.shared.routes import PIECE_BYTES

router = APIRouter(prefix="/v1", tags=["sessions"])

Seq = Annotated[int, Path(ge=0, description="the reply the link is in (`ConversationItem.seq`)")]
BROKEN_OFF = tuple(error for error, _ in STATUSES)  # what a piece fails with, once some were sent
PRIVATE = {"Cache-Control": "private, no-store"}


class FileLink(BaseModel):
    link: str = Field(min_length=1, max_length=LINK_CHARS, description="its address, as the reply's Markdown has it")


class FileContent(FileLink):
    tag: str = Field(pattern=r"^[0-9a-f]{32}$", description="`LinkedFile.tag`")


@router.post(
    "/sessions/{session_id}/items/{seq}/file",
    responses={
        400: {"description": "it may not be read, or not be shown safely: `detail` says why, for the owner"},
        404: {"description": "no such link in that reply, or no such reply of the session's own agent"},
        409: {"description": "its machine cannot be reached, or not yet: `detail` says why, for the owner"},
        410: {"description": "no such file (any more)"},
        415: {"description": "a folder, or not a regular file"},
        503: {"description": "too many files are being read just now: try again"},
    },
)
async def get_linked_file(
    session_id: str, seq: Seq, body: FileLink, _: OwnerDevice, directory: Directory, response: Response
) -> LinkedFile:
    """What a file is that the session's agent links in its reply `seq`, on the machine the session runs on: its real
    path, size and kind; nothing of its content. Relative links are looked for in the session's folder."""
    response.headers.update(PRIVATE)
    return await asyncio.to_thread(directory.linked_file, session_id, LinkAsk(seq, body.link))


@router.post(
    "/sessions/{session_id}/items/{seq}/file/content",
    response_class=Response,
    responses={
        200: {
            "content": {DOWNLOAD_TYPE: {"schema": {"type": "string", "format": "binary"}}},
            "description": "the file: all `Content-Length` bytes, or it breaks off (it got shorter, or was replaced)",
        },
        409: {"description": "another file is there now (`tag`), or its machine cannot be reached"},
        413: {"description": "larger than attachments.max_mb there"},
    },
)
async def get_linked_content(
    session_id: str, seq: Seq, body: FileContent, device: OwnerDevice, directory: Directory, audit: Audit
) -> Response:
    """The content of the file `POST …/file` told of, whatever it is as `application/octet-stream`, an attachment."""
    ask = LinkAsk(seq, body.link)
    found = await asyncio.to_thread(directory.linked_file, session_id, ask)
    if found.tag != body.tag:
        raise Conflict(CHANGED)
    if found.size > found.max_size:
        raise TooLarge(f"larger than {found.max_size // (1024 * 1024)} MB")

    async def piece(offset: int) -> bytes:
        length = min(PIECE_BYTES, found.size - offset)
        return await asyncio.to_thread(directory.read_linked, session_id, ask, found.tag, offset, length)

    first = await piece(0) if found.size else b""  # an error before anything is sent is answered as one
    detail = f"name={found.name} size={found.size}"
    await asyncio.to_thread(audit.record, device.name, "linked-file", session_id, detail)

    async def pieces() -> AsyncIterator[bytes]:
        data, offset = first, 0
        while data:
            yield data
            offset += len(data)
            # The size it had at first: more is not sent.
            try:
                data = await piece(offset) if offset < found.size else b""
            except BROKEN_OFF:
                return  # sent short, as one that got shorter is: the app sees it by Content-Length

    headers = {
        **SAFE_HEADERS,
        **PRIVATE,
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(found.name, safe='')}",
        "Content-Length": str(found.size),
    }
    return StreamingResponse(pieces(), media_type=DOWNLOAD_TYPE, headers=headers)
