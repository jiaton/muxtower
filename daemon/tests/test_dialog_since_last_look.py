"""A dialog that came up since the screen was last looked at: the session still says idle, and its input box is not
seen. Words let through at such a box (without an Enter, a command of the owner's, "send anyway") are looked at once
more, on the same capture: never typed at what reads as a dialog. An answer to one still is."""

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.directory import shown_is_dialog
from muxtower.sessions.titles import Titles
from muxtower.terminal.models import Sender, SendInput
from tests import dialog_captures, named_captures, screens
from tests.fakes import FakeTmux
from tests.test_mcp_fresh_start import _call
from tests.test_mcp_fresh_start import team as fresh_team  # noqa: F401 - a fixture
from tests.test_screen_layout import dialogs_of
from tests.test_submit import box, launch
from tests.test_task_box import team
from tests.test_teams import _tool

CLAUDE = load_runtimes(None)["claude-code"]
SAMPLES = {
    **dialogs_of("claude-code"),
    **{
        f"{module.__name__}.{k}": v
        for module in (dialog_captures, named_captures)
        for k, v in vars(module).items()
        if k.isupper() and isinstance(v, str)
    },
}
DIALOGS = {
    name: screen
    for name, screen in SAMPLES.items()
    if shown_is_dialog(CLAUDE.classify(screen)) and CLAUDE.box_state((screen, None)) is BoxState.NOT_KNOWN
}
ANYWAY = {"box_unseen_ok": True}
SHOWS = "it shows a dialog"


def test_every_dialog_of_the_samples_is_tried() -> None:
    assert set(dialogs_of("claude-code")) <= set(DIALOGS)
    assert "tests.dialog_captures.BASH" in DIALOGS


@pytest.mark.parametrize("name", DIALOGS)
def test_a_fresh_start_is_not_typed_at_it(fresh_team: Any, name: str) -> None:  # noqa: F811
    app, _, me, sid, pane, _ = fresh_team
    _, token = app.state.tokens.create("a phone")
    client, auth = TestClient(app), {"Authorization": f"Bearer {token}"}
    where = f"/v1/sessions/{sid}/fresh-start"
    pane.screen = DIALOGS[name]
    assert app.state.directory.get(sid).state == AgentState.IDLE
    for ask in (client.get, client.post):
        for params in ({}, ANYWAY):
            refused = ask(where, params=params, headers=auth)
            assert refused.status_code == 409 and SHOWS in refused.json()["detail"], refused.text
            assert "code" not in refused.json()  # no "go ahead" is offered
    with pytest.raises(Conflict, match=SHOWS):
        _call(app, me, sid)
    assert pane.sent == [] and app.state.directory.get(sid).fresh_start is None
    pane.screen = box("")
    assert client.post(where, headers=auth).status_code == 202
    assert pane.sent == [("text", "/clear"), ("key", "Enter")]


def test_one_that_comes_up_after_its_look_leaves_no_fresh_start_behind(
    fresh_team: Any, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:  # fmt: skip
    app, _, _, sid, pane, _ = fresh_team
    starts = app.state.sessions.fresh_starts
    pane.screen = screens.TRANSCRIPT_VIEW
    real = starts.repo.insert

    def insert(row: Any) -> bool:
        pane.screen = screens.PERMISSION
        return bool(real(row))

    monkeypatch.setattr(starts.repo, "insert", insert)
    with pytest.raises(Conflict, match=SHOWS):
        starts.start(sid, "a made-up handover", box_unseen_ok=True)
    assert pane.sent == [] and starts.repo.list() == [] and starts.phase(sid) is None
    monkeypatch.undo()
    pane.screen = box("")
    starts.start(sid, "a made-up handover")
    assert pane.sent == [("text", "/clear"), ("key", "Enter")]


BODIES = {
    "no enter": SendInput(text="1"),
    "a command": SendInput(text="/compact", enter=True),
    "anyway": SendInput(text="hello", enter=True, box_unseen_ok=True),
}


@pytest.mark.parametrize("how", BODIES)
@pytest.mark.parametrize("name", ["PERMISSION", "PLAN", "BASH"])
def test_the_owners_words_are_not_typed_at_it(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str, how: str
) -> None:
    """`send_input`: where a hub that does not hold them itself sends them to its node, too."""
    sid, pane = launch(client, auth, tmux, tmp_path)
    app.state.monitor.tick()
    pane.screen = getattr(screens, name, None) or getattr(dialog_captures, name)
    with pytest.raises(Conflict, match=SHOWS):
        app.state.directory.send_input(sid, BODIES[how])
    body = BODIES[how].model_dump(exclude_none=True)
    assert client.post(f"/v1/sessions/{sid}/input", json=body, headers=auth).status_code == 202  # held, as before
    assert pane.sent == []


def test_nor_are_an_agents_command_and_a_rename(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path
) -> None:
    token, worker, pane = team(app, client, tmux, tmp_path)
    pane.screen = box("")
    app.state.monitor.tick()
    pane.screen = screens.PERMISSION
    assert _tool(client, token, "send_message", session_id=worker.id, text="/compact").startswith("ERROR")
    titles = Titles(app.state.directory)
    titles.waiting[worker.id] = "Plan the launch"
    titles.flush()
    assert pane.sent == [] and titles.waiting == {worker.id: "Plan the launch"}


# --- as before --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sender", [Sender.OWNER, Sender.TEAM])
def test_an_answer_to_a_dialog_goes(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, sender: Sender
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()  # it is known to wait there
    app.state.directory.send_input(sid, SendInput(text="1", enter=True), sender=sender)
    app.state.directory.send_input(sid, SendInput(text="2"), sender=sender)
    app.state.directory.send_input(sid, SendInput(key="Escape"), sender=sender)
    assert pane.sent == [("text", "1"), ("key", "Enter"), ("text", "2"), ("key", "Escape")]


@pytest.mark.parametrize("how", BODIES)
def test_a_box_not_seen_with_no_dialog_takes_them(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, how: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    for screen in (screens.TRANSCRIPT_VIEW, "Made-up screen\n\n  words\n"):
        pane.sent.clear()
        pane.screen = screen
        body = BODIES[how].model_dump(exclude_none=True)
        assert client.post(f"/v1/sessions/{sid}/input", json=body, headers=auth).status_code == 204
        assert pane.sent[0] == ("text", BODIES[how].text)
