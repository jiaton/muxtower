"""A session not listed is not taken for ended at once: after a start its source may still be reading, its computer may
not be back (`sessions/missing.py`). By both that watch: `watch_session`, and the concierge."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from muxtower.app import create_app
from muxtower.config import load_settings
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import CreateSession
from muxtower.sources.remote_control.service import RemoteControlSource
from tests.fakes import FakeTmux
from tests.rc_fakes import FakeRemoteControl, session
from tests.test_nodes import report

pytestmark = pytest.mark.usefixtures("signed_in")


class Hub:
    """A hub that watches one session of the account's, started again at will: its account is read by `read` only."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path, self.tmux, self.port = tmp_path, FakeTmux(), FakeRemoteControl()
        self.port.sessions = [session("cse_desk", title="desk")]
        self.start()
        self.read()

    def start(self) -> None:
        self.source = RemoteControlSource(self.port, {"env_box": "build-box"})
        settings = load_settings(
            config_file=self.tmp_path / "none.toml", env={},
            overrides={
                "state_dir": self.tmp_path / "s", "config_dir": self.tmp_path / "c", "serve_ui": False,
                "adopt_sockets": [], "concierge.enabled": True, "concierge.cwd": self.tmp_path / "home",
            },
        )  # fmt: skip
        self.app: Any = create_app(settings, tmux=self.tmux, run_loops=False, remote_control=self.source)
        self.concierge, self.watches = self.app.state.concierge, self.app.state.watches
        self.now = 0.0
        self.concierge.missing.clock = self.watches.missing.clock = lambda: self.now

    def read(self) -> None:
        self.source.tick()

    # a computer joined to it

    def joins(self) -> None:
        self.app.state.nodes.claim("mac")

    def links(self) -> None:
        async def nothing(_: object) -> None: ...

        self.link = NodeLink("mac", nothing, nothing)

        async def take() -> None:
            self.app.state.nodes.take("mac", self.link, Hello(protocol=PROTOCOL, name="mac", version="1"))

        asyncio.run(take())

    def lists(self, *sessions: dict[str, Any]) -> None:
        self.app.state.nodes.on_event("mac", "sessions", list(sessions))
        self.app.state.nodes.flush()

    def drops(self) -> None:
        async def detach() -> None:
            self.app.state.nodes.detach("mac", self.link)

        asyncio.run(detach())
        self.app.state.nodes.flush()

    def told(self, watcher: str = "lead") -> list[str]:
        """What a look adds to the events of `watcher`, which is not there to be typed into."""
        known = [t.number for t in self.watches.recorded(watcher, 0, 100)]
        self.watches.updates()
        return [t.line for t in self.watches.recorded(watcher, max(known, default=0))]


@pytest.fixture
def hub(tmp_path: Path) -> Hub:
    return Hub(tmp_path)


def test_the_concierge_is_not_told_that_one_ended_while_its_account_is_still_read(hub: Hub) -> None:
    hub.concierge.watch("cse_desk")
    hub.start()
    assert hub.concierge.updates() == []  # another source's news woke it first
    hub.read()
    assert hub.concierge.updates() == [] and hub.concierge.state.watched == ["cse_desk"]


def test_nor_is_a_session_that_watches_it_and_what_it_finished_meanwhile_is_told_once(hub: Hub) -> None:
    hub.watches.watch("lead", "cse_desk")
    hub.start()
    assert hub.watches._holding  # looked at again, though nothing changes
    assert hub.told() == [] and hub.watches._holding
    hub.now = 90
    assert hub.told() == []
    hub.read()
    hub.now = 1000
    assert hub.told() == [] and "cse_desk" in hub.watches._watchers["lead"].watched


def test_not_listed_for_two_minutes_it_has_ended_for_every_watcher(hub: Hub) -> None:
    hub.watches.watch("lead", "cse_desk")
    hub.watches.watch("other", "cse_desk")
    hub.concierge.watch("cse_desk")
    hub.start()
    assert hub.told() == hub.concierge.updates() == []
    hub.now = 119.9
    assert hub.told() == hub.concierge.updates() == []
    hub.now = 120
    [line] = hub.told()
    assert 'name="desk" ended; no longer watched.' in line and len(hub.watches.recorded("other", 0)) == 1
    assert len(hub.concierge.updates()) == 1
    assert hub.told() == hub.concierge.updates() == []
    hub.start()
    assert hub.told() == [] and not hub.watches._watchers["lead"].watched  # no longer watched, also after a start


def test_one_on_a_computer_that_is_back_after_90_seconds_did_not_end(hub: Hub) -> None:
    hub.joins()
    hub.links()
    hub.lists(report(id="a1"))
    hub.watches.watch("lead", "mac~a1")
    hub.drops()
    hub.start()
    assert hub.told() == []
    hub.now = 90
    hub.links()
    hub.lists(report(id="a1"))
    assert hub.told() == []
    hub.now = 1000
    assert hub.told() == []


def test_never_while_its_computer_is_offline_and_two_minutes_from_its_list(hub: Hub) -> None:
    hub.joins()
    hub.links()
    hub.lists(report(id="a1"), report(id="b2"))
    hub.watches.watch("lead", "mac~a1")
    hub.concierge.watch("mac~a1")
    hub.lists(report(id="b2"))  # gone from its list, and offline before two minutes are over
    assert hub.told() == hub.concierge.updates() == []
    hub.now = 60
    hub.drops()
    for hub.now in (200, 90_000):
        assert hub.told() == hub.concierge.updates() == []
    hub.start()
    hub.now = 90_000
    assert hub.told() == hub.concierge.updates() == []
    hub.links()  # its list has not come yet
    for _ in range(3):
        hub.now += 500
        assert hub.told() == hub.concierge.updates() == []
    hub.lists(report(id="b2"))
    assert hub.told() == hub.concierge.updates() == []
    hub.now += 120
    assert len(hub.told()) == len(hub.concierge.updates()) == 1


def test_one_of_a_computer_taken_off_has_ended(hub: Hub) -> None:
    hub.joins()
    hub.lists(report(id="a1"))
    hub.watches.watch("lead", "mac~a1")
    hub.app.state.nodes.revoke("mac")
    assert hub.told() == []
    hub.now = 120
    assert len(hub.told()) == 1


def test_one_archived_meanwhile_is_told_at_once(hub: Hub, tmp_path: Path) -> None:
    worker = hub.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    hub.watches.watch("lead", worker.id)
    hub.app.state.archiver.archive(worker.id)
    hub.start()
    [line] = hub.told()
    assert 'name="worker" ended; no longer watched.' in line


def test_a_watcher_not_listed_yet_keeps_its_watches_and_hears_later(
    hub: Hub, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a computer: offline it is not written to; back, it is told once; gone for two minutes, forgotten."""
    sent: list[tuple[str, str]] = []
    worker = hub.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    hub.joins()
    hub.links()
    hub.lists(report(id="a1"))
    hub.watches.watch("mac~a1", worker.id)
    hub.drops()
    hub.app.state.archiver.archive(worker.id)
    hub.start()

    def typed(session_id: str, body: Any) -> bool:
        sent.append((session_id, body.text))
        return True

    monkeypatch.setattr(hub.app.state.directory, "send_if_no_dialog", typed)
    assert len(hub.told("mac~a1")) == 1
    hub.watches.deliver()
    assert sent == []  # offline
    hub.links()
    hub.lists()
    hub.watches.deliver()
    hub.now = 90
    hub.watches.deliver()
    assert sent == [] and hub.watches.waits_for("mac~a1")
    hub.lists(report(id="a1"))
    hub.watches.deliver()
    hub.watches.deliver()
    [(to, text)] = sent
    assert to == "mac~a1" and "ended" in text
    hub.lists()
    hub.watches.deliver()
    hub.now += 119
    hub.watches.deliver()
    assert hub.watches.recorded("mac~a1", 0)
    hub.now += 1
    hub.watches.deliver()
    hub.start()
    assert hub.watches.recorded("mac~a1", 0) == []


def test_a_question_it_last_reported_before_it_went_offline_is_told_after_the_start(hub: Hub) -> None:
    hub.joins()
    hub.links()
    hub.lists(report(id="a1", state=AgentState.BUSY))
    hub.watches.watch("lead", "mac~a1")
    asks = report(id="a1", state=AgentState.NEEDS_PERMISSION, needs_attention=True)
    hub.lists(asks)  # and the hub stops before it looked
    hub.start()
    assert hub.told() == []
    hub.links()
    hub.lists(asks)
    [line] = hub.told()
    assert "needs the owner" in line


def test_one_that_goes_missing_while_it_is_watched_is_looked_at_again(hub: Hub) -> None:
    hub.watches.watch("lead", "cse_desk")
    assert hub.told() == [] and not hub.watches._holding
    hub.start()
    hub.read()
    assert hub.told() == [] and not hub.watches._holding
    hub.source.sessions.clear()
    assert hub.told() == [] and hub.watches._holding


def test_a_watcher_archived_on_its_computer_is_forgotten_at_once(hub: Hub, tmp_path: Path) -> None:
    worker = hub.app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="worker"))
    hub.joins()
    hub.links()
    hub.lists(report(id="a1"))
    hub.watches.watch("mac~a1", worker.id)
    hub.watches.deliver()
    assert "mac~a1" in hub.watches._watchers
    hub.lists(report(id="a1", archived_at=datetime(2026, 1, 5, tzinfo=UTC)))
    hub.watches.deliver()
    assert "mac~a1" not in hub.watches._watchers
