"""GET /v1/folders. A device's only, the owner's: the `muxtower` command's token, which an agent can read, gets none,
and there is no MCP tool."""

import logging

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from muxtower.auth.deps import OwnerDevice
from muxtower.errors import Conflict, NotFound, Unavailable
from muxtower.folders.lister import FolderLister
from muxtower.nodes.hub import Nodes
from muxtower.nodes.protocol import supports

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["sessions"])

NODE_SECONDS = 2.0  # it answers within one (`FolderLister`)


class Folders(BaseModel):
    folders: list[str] = Field(description="in full, by name, at most 30")


@router.get("/folders")
async def list_folders(
    request: Request, _: OwnerDevice,
    typed: str = Query(max_length=4096, description="a path so far: `/…` or `~/…`"),
    node: str | None = Query(default=None, description="that node's folders instead of this machine's"),
) -> Folders:  # fmt: skip
    """The folders matching a path being typed, one level: any the daemon's user can read, hidden ones once a dot is
    typed. Never an error for want of an answer: empty after a second, for a folder that cannot be read, and for a node
    that is offline or too old to list its own."""
    lister: FolderLister = request.app.state.folders
    return Folders(folders=await (_on_node(request.app.state.nodes, node, typed) if node else lister.list(typed)))


async def _on_node(nodes: Nodes, name: str, typed: str) -> list[str]:
    try:
        link = nodes.link_of(name)
        if not supports(link.protocol_version, "list_folders"):
            return []
        found = await link.call("list_folders", {"typed": typed}, NODE_SECONDS)
    except (Conflict, NotFound, Unavailable) as exc:
        logger.debug("no folders from %s: %s", name, exc)
        return []
    return [str(folder) for folder in found] if isinstance(found, list) else []
