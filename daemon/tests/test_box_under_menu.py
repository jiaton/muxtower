"""OpenCode draws its commands (ctrl+p) and its sessions (ctrl+x l) over its input box and can leave the box whole and
empty: what is typed then goes into the menu, whose Enter takes what it is on ("Exit the app" among them). tmux's cursor
says who has the keys. Its own screens (1.18.30, a CLI alone in a scratch home, made-up words), each with its cursor:
`opencode_menus/`. start, after: no turn yet, or one that ended. closed: the menu shut again. other-window, detached:
nobody looks at the pane."""

import json
import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import BoxInShell, BoxNotKnown, BoxTaken
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import ANSI, load_runtimes
from muxtower.terminal.models import Sender, SendInput
from tests import opencode_captures
from tests.fakes import FakePane, FakeTmux
from tests.test_submit import launch

FILES = Path(__file__).with_name("opencode_menus")
CURSORS = {name: (x, y) for name, (x, y) in json.loads((FILES / "cursors.json").read_text()).items()}
SCREENS = {path.stem: path.read_text() for path in sorted(FILES.glob("*.ansi"))}
MENUS = [name for name in SCREENS if name.startswith(("menu-", "sessions-"))]
OVER_IT = [name for name in MENUS if name.endswith("-100x45")]  # the box whole under it
OPENCODE = load_runtimes(None)["opencode"]


def shows(pane: FakePane, name: str) -> None:
    pane.ansi, pane.cursor = SCREENS[name], CURSORS[name]
    pane.screen = ANSI.sub("", SCREENS[name])


@pytest.mark.parametrize("name", SCREENS)
def test_the_box_is_empty_only_while_it_has_the_keys(name: str) -> None:
    state = BoxState.NOT_KNOWN if name in MENUS else BoxState.TAKEN if name.startswith("draft-") else BoxState.EMPTY
    assert OPENCODE.box_state((SCREENS[name], CURSORS[name])) is state
    assert OPENCODE.composer_empty(SCREENS[name], CURSORS[name]) is (state is BoxState.EMPTY)


@pytest.mark.parametrize("name", MENUS)
def test_nothing_is_typed_into_a_menu(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "opencode")
    shows(pane, name)
    for sender in Sender:
        with pytest.raises(BoxNotKnown):
            app.state.terminal.send(sid, SendInput(text="Hi", enter=True), sender)
    refused = client.post(f"/v1/sessions/{sid}/input", json={"text": "Hi", "enter": True}, headers=auth)
    assert refused.status_code == 409 and refused.json()["code"] == "input_box_not_known"
    assert pane.sent == []


@pytest.mark.parametrize("name", ["menu-after-100x45", "sessions-after-100x45"])
def test_a_menu_over_the_box_reads_idle_so_the_cursor_alone_holds_a_message(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    """No rule for a screen says so: the same screen with the cursor in the box takes the message."""
    assert OPENCODE.classify(ANSI.sub("", SCREENS[name]), width=100).state == AgentState.IDLE
    sid, pane = launch(client, auth, tmux, tmp_path, "opencode")
    shows(pane, name)
    directory = app.state.directory
    with pytest.raises(BoxNotKnown):
        directory.send_if_no_dialog(sid, SendInput(text="Hi", enter=True))
    assert pane.sent == []
    shows(pane, name.replace("menu", "closed").replace("sessions", "closed"))
    assert directory.send_if_no_dialog(sid, SendInput(text="Hi", enter=True)) is True
    assert ("text", "Hi") in pane.sent


@pytest.mark.parametrize("name", ["draft-100x45", "shell-empty-100x45", "shell-command-100x45"])
def test_a_menu_over_a_draft_or_shell_mode_opens_no_way_past_it(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    """Not known would let the owner send it anyway."""
    sid, pane = launch(client, auth, tmux, tmp_path, "opencode")
    pane.screen, pane.cursor = opencode_captures.COLOURED[name], CURSORS["menu-start-100x45"]
    with pytest.raises(BoxTaken if name.startswith("draft") else BoxInShell):
        app.state.terminal.send(sid, SendInput(text="Hi", enter=True, box_unseen_ok=True))
    assert pane.sent == []


@pytest.mark.parametrize("name", OVER_IT)
def test_after_an_error_nothing_goes_into_a_menu_either(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "opencode")
    shows(pane, name)
    with pytest.raises(BoxNotKnown):
        app.state.directory._box_empty(sid)
    shows(pane, "after-100x45")
    assert app.state.directory._box_empty(sid) is True


def test_a_cursor_tmux_does_not_give_is_said_once(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "opencode")
    shows(pane, "after-100x45")
    with caplog.at_level(logging.WARNING):
        app.state.terminal.send(sid, SendInput(text="one", enter=True))
        assert "no cursor" not in caplog.text
        pane.cursor = None
        app.state.terminal.send(sid, SendInput(text="two", enter=True))
        app.state.terminal.send(sid, SendInput(text="three", enter=True), Sender.TEAM)
        app.state.directory._box_empty(sid)
    said = [record.getMessage() for record in caplog.records if "no cursor" in record.getMessage()]
    assert len(said) == 1 and sid in said[0] and "Made-up" not in said[0]
    assert [what for kind, what in pane.sent if kind == "text"] == ["one", "two", "three"]
