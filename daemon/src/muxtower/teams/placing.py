"""Every session's project worked out once, as soon as it is listed (not only when a team tool asks), so
the app's lists and `my_team` say the same from the start (`TeamService.member` keeps what it found)."""

import asyncio
import logging
from typing import Any

from muxtower.infra.bus import EventBus
from muxtower.teams.checkout import RETRY_SECONDS
from muxtower.teams.service import TeamService

logger = logging.getLogger("muxtower.teams")

SETTLE_SECONDS = 2.0  # a burst of list changes is one look


def place_new(teams: TeamService) -> int:
    """Blocking (git, cached). Works out the project of each listed session that has none kept yet; returns how many
    it did (not one whose folder git did not answer in: `unplaced`)."""
    placed = 0
    for session in teams.directory.told_list():
        if session.archived_at or session.interrupted_at:
            continue
        kept = teams.kept(session.id)
        if kept is None or kept.project is None:
            teams.member(session)
            placed += not teams.unplaced(session)
    return placed


def unplaced(teams: TeamService) -> bool:
    """Blocking (the listing). Whether a session here still has no project: git did not answer in its folder."""
    return any(teams.unplaced(s) for s in teams.directory.told_list() if not (s.archived_at or s.interrupted_at))


async def run_loop(teams: TeamService, bus: EventBus) -> None:
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    bus.subscribe("sessions", queue)
    while True:
        left = False
        try:
            await asyncio.to_thread(place_new, teams)
            left = await asyncio.to_thread(unplaced, teams)
        except Exception:
            logger.exception("could not work out the sessions' projects")
        try:
            await asyncio.wait_for(queue.get(), RETRY_SECONDS if left else None)
        except TimeoutError:
            continue  # asked again: git may answer by now
        await asyncio.sleep(SETTLE_SECONDS)
        while not queue.empty():
            queue.get_nowait()
