from fastapi import APIRouter, Request

from muxtower.auth.deps import CurrentDevice
from muxtower.search.service import SearchQuestion, SearchResult, SearchService, SearchStatus

router = APIRouter(prefix="/v1", tags=["search"])


@router.get("/search/status")
def search_status(request: Request, _: CurrentDevice) -> SearchStatus:
    """Full-text search here (off, indexing, caught up, its size) and on each node."""
    service: SearchService = request.app.state.search
    return service.statuses()


@router.post("/search")
def search(body: SearchQuestion, request: Request, _: CurrentDevice) -> SearchResult:
    """What was said in the conversations, best matches first: prompts and replies of every session here
    and (a hub) on its nodes, archived ones too. A node too slow to answer is named in `late`; ask it alone
    with `node`. Changes nothing; a POST because what is searched for travels in the body, never in a query, so no
    access log holds it."""
    service: SearchService = request.app.state.search
    return service.search(body.q, body.limit, body.node)
