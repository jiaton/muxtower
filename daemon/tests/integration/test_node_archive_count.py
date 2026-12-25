"""The hub archives a node's session: how many held messages were not sent is the node's word, which counts them as it
lets them go, never the hub's copy of the session, which is as old as the node's last report. Over a real link."""

import base64
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from muxtower.app import create_app
from tests import screens
from tests.fakes import FakeTmux
from tests.integration.test_node_link import Running, _free_port, _settings, _until, hub  # noqa: F401


class Linked:
    """A node with one session, at a dialog, and its hub, driven as a phone does."""

    def __init__(self, hub_app: FastAPI, url: str, root: Path, screen: str = screens.PERMISSION) -> None:
        self.hub = hub_app
        _, self.token = hub_app.state.tokens.create("phone")
        self.phone = httpx.Client(base_url=url, headers={"Authorization": f"Bearer {self.token}"}, timeout=10)
        tmux = FakeTmux()
        self.node = create_app(_settings(root, "mac", _free_port()), tmux=tmux, run_loops=False)
        self.pane = tmux.add_pane("default", "work", "claude")
        self.pane.screen = screen
        self.node.state.monitor.tick()
        self.link = Running(self.node.state.hub.run_loop())
        self.node.state.hub.join(url, hub_app.state.pairing.create_code("phone").code)
        self.id: str = _until(self._listed)["id"]
        self.there = self.id.split("~")[1]

    def _listed(self) -> dict[str, Any] | None:
        return next((s for s in self.phone.get("/v1/sessions").json() if s.get("node") == "mac"), None)

    def view(self) -> dict[str, Any]:
        found: dict[str, Any] = self.phone.get(f"/v1/sessions/{self.id}").json()
        return found

    def hold(self, *texts: str) -> None:
        for text in texts:
            sent = self.phone.post(f"/v1/sessions/{self.id}/input", json={"text": text, "enter": True})
            assert sent.status_code == 202

    def reported(self, check: Callable[[dict[str, Any]], object]) -> None:
        self.link.call(self.node.state.bus.publish, "sessions", None)
        _until(lambda: check(self.view()))

    def reports_no_more(self) -> None:
        """What changes there from now on does not reach the hub's copy: as within a report's 0.3 s."""
        said = self.node.state.hub.api.sessions()
        self.node.state.hub.api.sessions = lambda: said

    def archive(self) -> None:
        assert self.phone.post(f"/v1/sessions/{self.id}/archive").status_code == 204

    def not_sent(self) -> tuple[int, bool]:
        """As the hub shows it archived: how many, and whether with the login's notice."""
        view = self.view()
        assert view["archived_at"] and view["held_inputs"] == []
        assert self.node.state.directory.held(self.there) == 0 and self.pane.sent == []
        return view["held_not_sent"], view["login_input_notice_id"] is not None

    def answers(self, change: Callable[[Any], Any]) -> None:
        """The node's answer to `archive`, changed on its way: another version's."""
        api = self.node.state.hub.api
        real = api.handle

        def handle(method: str, params: dict[str, Any]) -> Any:
            said = real(method, params)
            return change(said) if method == "archive" else said

        api.handle = handle


@pytest.fixture
def linked(hub: tuple[FastAPI, str], tmp_path: Path) -> Iterator[Linked]:  # noqa: F811
    pair = Linked(*hub, tmp_path)
    yield pair
    pair.link.stop()


def test_what_was_held_since_the_last_report_is_counted(linked: Linked) -> None:
    linked.reports_no_more()
    linked.hold("one", "two")
    linked.archive()
    assert linked.not_sent() == (2, False)


def test_so_it_is_when_an_agent_archives_it(linked: Linked) -> None:
    linked.reports_no_more()
    linked.hold("one", "two")
    call = {"name": "archive_session", "arguments": {"session_id": linked.id}}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call}
    result = linked.phone.post("/v1/mcp", json=body).json()["result"]
    assert not result["isError"], result
    assert linked.not_sent() == (2, False)


def test_what_was_let_go_since_the_last_report_is_not(linked: Linked) -> None:
    linked.hold("one", "two")
    linked.reported(lambda s: len(s["held_inputs"]) == 2)
    linked.reports_no_more()
    for held in linked.view()["held_inputs"]:
        assert linked.phone.delete(f"/v1/sessions/{linked.id}/held-inputs/{held['id']}").status_code == 204
    linked.archive()
    assert linked.not_sent() == (0, False)


def test_what_was_held_through_a_login_is_said_by_its_notice(
    hub: tuple[FastAPI, str],  # noqa: F811
    tmp_path: Path,
) -> None:
    linked = Linked(*hub, tmp_path, screens.LOGIN_SELECT)
    try:
        linked.reports_no_more()
        linked.hold("example-code")
        linked.archive()
        assert linked.not_sent() == (0, True)
        kept = linked.node.state.archiver.archive_store.get(linked.there)
        assert linked.view()["login_input_notice_id"] == kept.login_input_notice_id  # one notice, dismissed once
    finally:
        linked.link.stop()


def test_a_notice_that_is_gone_there_goes_here_too(linked: Linked) -> None:
    directory = linked.node.state.directory
    linked.hold("example-code")
    directory._mark_login(linked.there)
    directory._leave_login(linked.there)
    linked.reported(lambda s: s["login_input_notice_id"])
    linked.reports_no_more()
    directory._clear_login_notice(linked.there)
    linked.archive()
    assert linked.not_sent() == (1, False)


def test_the_node_says_what_its_own_archive_does(linked: Linked) -> None:
    linked.hold("one")
    said = linked.hub.state.directory.nodes.call("mac", "archive", {"session_id": linked.there})
    assert said == {"held_not_sent": 1, "login_input_notice_id": None}


def test_an_older_node_says_nothing_and_the_hub_counts_from_its_copy(
    linked: Linked, caplog: pytest.LogCaptureFixture
) -> None:
    linked.hold("one", "two")
    linked.reported(lambda s: len(s["held_inputs"]) == 2)
    linked.answers(lambda _: None)
    linked.archive()
    assert linked.not_sent() == (2, False)
    assert "how many held messages" not in caplog.text


@pytest.mark.parametrize(
    "wrong",
    [
        True,
        7,
        "2",
        [2, None],
        {},
        {"held_not_sent": 9},
        {"held_not_sent": -1, "login_input_notice_id": None},
        {"held_not_sent": 1.5, "login_input_notice_id": None},
        {"held_not_sent": True, "login_input_notice_id": None},
        {"held_not_sent": None, "login_input_notice_id": None},
        {"held_not_sent": 9, "login_input_notice_id": 5},
        {"held_not_sent": 9, "login_input_notice_id": ""},
        {"held_not_sent": 9, "login_input_notice_id": "x" * 65},
    ],
)
def test_an_answer_that_makes_no_sense_never_fails_the_archive(
    linked: Linked, caplog: pytest.LogCaptureFixture, wrong: Any
) -> None:
    linked.hold("one", "two")
    linked.reported(lambda s: len(s["held_inputs"]) == 2)
    linked.answers(lambda _: wrong)
    with caplog.at_level(logging.WARNING, "muxtower.nodes"):
        linked.archive()
    assert linked.not_sent() == (2, False)
    assert "how many held messages" in caplog.text


def test_a_picture_is_held_on_the_node_and_goes_as_the_hub_archives_it(linked: Linked, tmp_path: Path) -> None:
    content = b"\x89PNG\r\n\x1a\na made-up picture"
    picture = {"media_type": "image/png", "data": base64.b64encode(content).decode()}
    body = {"text": "look", "enter": True, "images": [picture]}
    assert linked.phone.post(f"/v1/sessions/{linked.id}/input", json=body).status_code == 202
    assert [p.read_bytes() for p in (tmp_path / "mac" / "held").iterdir()] == [content]
    assert not (tmp_path / "nas" / "held").exists()  # the hub keeps none
    linked.archive()
    assert linked.not_sent() == (1, False)
    assert list((tmp_path / "mac" / "held").iterdir()) == []
