"""What the `muxtower` command does at once on a joined computer reaches the hub's Todo over a real link, and is
pushed there, whatever the joined computer's clock says. Made-up data only."""

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.app import create_app
from muxtower.auth.ports import CLI_TOKEN_NAME
from tests.command_client import command_client
from tests.fakes import FakeTmux
from tests.integration.test_node_link import Running, _free_port, _settings, _until, hub  # noqa: F401 - fixture

Hub = tuple[FastAPI, str]


@pytest.fixture
def joined(hub: Hub, tmp_path: Path) -> Iterator[FastAPI]:  # noqa: F811 - the fixture
    """Joined and linked, under the name the hub gave it: another computer there is named as it is."""
    app, url = hub
    app.state.nodes.claim("mac")
    node = create_app(_settings(tmp_path, "mac", _free_port()), tmux=FakeTmux(), run_loops=False)
    link = Running(node.state.hub.run_loop())
    try:
        node.state.hub.join(url, app.state.pairing.create_code(CLI_TOKEN_NAME).code)
        _until(lambda: node.state.hub.status().connected and node.state.hub.hub_protocol)
        yield node
    finally:
        link.stop()


def _told(app: FastAPI) -> list[str]:
    return [i.text for i in app.state.inbox.inbox().items if "asked to" in i.text]


def test_leaving_then_pairing_the_hub_has_heard_of_the_leaving(hub: Hub, joined: FastAPI) -> None:  # noqa: F811 - the fixture
    command = command_client(joined)
    assert command.delete("/v1/hub").status_code == 204
    assert command.post("/v1/pair/codes").status_code == 200  # no device was ever paired here
    [told] = _told(hub[0])
    assert "on mac-2 asked to leave its hub" in told


def test_the_hub_pushes_it_at_once_though_the_clock_here_is_ahead(
    hub: Hub,  # noqa: F811 - the fixture
    joined: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Ahead(datetime):
        @classmethod
        def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
            return datetime.fromtimestamp(time.time(), UTC) + timedelta(hours=1)

    monkeypatch.setattr("muxtower.nodes.client.datetime", Ahead)
    assert command_client(joined).post("/v1/pair/codes").status_code == 200
    firing = hub[0].state.inbox_schedule.work
    pushed: list[str] = []
    monkeypatch.setattr(firing, "notify", lambda title, body, item: pushed.append(body))
    assert firing.fire_due() == 1
    assert ["on mac-2 asked to make a pairing code" in body for body in pushed] == [True]


@pytest.mark.parametrize("why", ["hangs", "is too old"])
def test_a_hub_that_does_not_answer_holds_nothing_up(
    hub: Hub,  # noqa: F811 - the fixture
    joined: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
    why: str,
) -> None:
    def add(*args: object) -> None:
        time.sleep(3)

    if why == "hangs":
        monkeypatch.setattr(hub[0].state.inbox, "add", add)
    else:
        monkeypatch.setattr(hub[0].state, "inbox", None)
    started = time.monotonic()
    assert command_client(joined).delete("/v1/hub").status_code == 204
    assert time.monotonic() - started < 4
    assert joined.state.hub.store.load() is None
