"""POST /v1/folders. A device's only, the owner's: the `muxtower` command's token, which an agent can read, gets none,
and there is no MCP tool. What is typed travels in a JSON body, never in the query: no access log (the daemon's own, a
proxy's) holds it."""

import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from muxtower.auth.deps import OwnerDevice
from muxtower.errors import Conflict, NotFound, Unavailable
from muxtower.folders.lister import FolderLister
from muxtower.nodes.hub import Nodes
from muxtower.nodes.protocol import supports

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1", tags=["sessions"])

NODE_SECONDS = 2.0  # it answers within one (`FolderLister`)


class FoldersAsked(BaseModel):
    model_config = ConfigDict(extra="forbid")
    typed: str = Field(max_length=4096, description="a path so far: `/…` or `~/…`")
    node: str | None = Field(default=None, description="that node's folders instead of this machine's")


class Folders(BaseModel):
    folders: list[str] = Field(description="in full, by name, at most 30")


@router.post("/folders")
async def list_folders(body: FoldersAsked, request: Request, _: OwnerDevice) -> Folders:
    """The folders matching a path being typed, one level: any the daemon's user can read, hidden ones once a dot is
    typed. Never an error for want of an answer: empty after a second, for a folder that cannot be read, and for a node
    that is offline or too old to list its own."""
    lister: FolderLister = request.app.state.folders
    if body.node:
        return Folders(folders=await _on_node(request.app.state.nodes, body.node, body.typed))
    return Folders(folders=await lister.list(body.typed))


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
