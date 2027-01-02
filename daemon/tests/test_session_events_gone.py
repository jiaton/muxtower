"""What a run is said to have told, where the sessions it goes by are gone. Made-up data only."""

from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.triggers.plan_store import stamp
from tests.fakes import FakeTmux
from tests.session_doings import Doings
from tests.session_triggers import events, made
from tests.timers import Hub


@pytest.fixture
def hub(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Hub:
    return Hub(app, tmux, tmp_path)


@pytest.mark.parametrize(
    ("whats", "said"),
    [(["ended"], "ended"), (["ended", "ended"], "ended"), (["ended", "finished"], None), (["finished"], "finished")],
)
def test_what_a_run_told_of(hub: Hub, whats: list[str], said: str | None) -> None:
    tid = made(hub, hub.agent("pm"), events("s0", "s1"))
    for n, what in enumerate(whats):
        hub.store.runs.events.add(tid, f"s{n}", what, stamp(hub.clock), f"writer-{n}", f"writer-{n} {what}")
    hub.engine.round()
    told = hub.run(tid).told
    assert told is not None and (told.count, told.what) == (len(whats), said)


def test_the_hub_says_that_an_archived_one_ended(hub: Hub) -> None:
    """The whole way: found, handed over, and read by an app."""
    do = Doings(hub)
    writer, pm = hub.agent("writer"), hub.agent("pm")
    tid = made(hub, pm, events(writer))
    do.look()
    hub.says(writer, archived_at=hub.clock)
    do.look()
    hub.engine.round()
    hub.over(tid)
    told = hub.client.get("/v1/triggers", headers=hub.auth).json()[0]["last_run"]["told"]
    assert told == {"count": 1, "what": "ended", "first": [{"session_id": writer, "name": "writer"}]}
