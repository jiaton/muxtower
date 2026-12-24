"""OpenCode's dialogs, read off the screen while its link is down (`opencode_captures`): each at every size, and what
is sent then waits. Typed there, its Enter took the choice picked: an edit was approved, a question answered."""

import time

import pytest
from fastapi import FastAPI

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import screens
from tests.fakes import FakeTmux
from tests.opencode_captures import SCREENS, width
from tests.test_held_persisted import _client

OPENCODE = load_runtimes(None)["opencode"]
PERMISSIONS = [n for n in SCREENS if n.startswith(("command-", "edit-", "fetch-", "long-"))]
OWNERS = [n for n in SCREENS if n.startswith(("always-", "reject-", "question-", "several-", "two-", "own-"))]
DIALOGS = PERMISSIONS + OWNERS
NONE = [n for n in SCREENS if n not in DIALOGS]
CHOICES = "Allow once   Allow always   Reject"


def rows(name: str) -> list[str]:
    return SCREENS[name].rstrip("\n").split("\n")


@pytest.mark.parametrize("name", DIALOGS)
def test_a_dialog_is_known_at_every_size(name: str) -> None:
    found = OPENCODE.classify(SCREENS[name], width=width(name))
    assert found.state == (AgentState.NEEDS_PERMISSION if name in PERMISSIONS else AgentState.NEEDS_ANSWER)
    assert not found.options  # which one is picked shows only in colour


def held(app: FastAPI, tmux: FakeTmux, screen: str, columns: int) -> bool:
    """A message sent there waits, with nothing typed."""
    client, auth = _client(app)
    pane = tmux.add_pane("default", "work", "opencode")
    pane.screen, pane.width = screen, columns
    app.state.monitor.tick()
    [session] = client.get("/v1/sessions", headers=auth).json()
    url = f"/v1/sessions/{session['id']}"
    client.post(f"{url}/input", headers=auth, json={"text": "Hi", "enter": True})
    for _ in range(3):
        app.state.monitor.tick()
        app.state.directory.deliver_held()
    return pane.sent == [] and len(client.get(url, headers=auth).json()["held_inputs"]) == 1


@pytest.mark.parametrize("name", DIALOGS)
def test_a_message_sent_at_a_dialog_is_not_typed(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    assert held(app, tmux, SCREENS[name], width(name))


@pytest.mark.parametrize("name", [n for n in PERMISSIONS if CHOICES in SCREENS[n]])
def test_a_permission_with_its_title_off_the_screen_is_one(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    lines = rows(name)
    at = next(i for i, line in enumerate(lines) if "△ Permission" in line)
    screen = "\n".join(lines[at + 1 :])
    assert OPENCODE.classify(screen, width=width(name)).state == AgentState.NEEDS_PERMISSION
    assert held(app, tmux, screen, width(name))


@pytest.mark.parametrize("name", [n for n in DIALOGS if n.startswith(("command-", "always-", "reject-", "question-"))])
def test_a_dialog_with_its_end_off_the_screen_is_one(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    lines = [line for line in rows(name) if line.strip()]
    marks = ("△", "1. ")
    first = max(i for i, line in enumerate(lines) if any(mark in line for mark in marks))
    for end in range(first + 1, len(lines)):
        state = OPENCODE.classify("\n".join(lines[:end]), width=width(name)).state
        assert state in (AgentState.NEEDS_PERMISSION, AgentState.NEEDS_ANSWER), lines[:end][-3:]
    assert held(app, tmux, "\n".join(lines[: first + 1]), width(name))


@pytest.mark.parametrize("name", NONE)
def test_with_the_input_box_up_nothing_is_a_dialog(name: str) -> None:
    """A reply that draws one, a draft that names one."""
    asks = (AgentState.NEEDS_PERMISSION, AgentState.NEEDS_ANSWER)
    assert OPENCODE.classify(SCREENS[name], width=width(name)).state not in asks


QUOTED = f"     △ Permission required\n\n     $ echo made-up\n\n     {CHOICES}\n\n"
SAID = f"  ┃\n  ┃  △ Permission required\n  ┃\n  ┃   {CHOICES}\n  ┃\n\n"


@pytest.mark.parametrize("above", [QUOTED, SAID], ids=["in a reply", "in a message"])
@pytest.mark.parametrize("name", ["busy-100x45", "draft-100x45", "quoted-100x45"])
def test_a_quoted_permission_is_none(name: str, above: str) -> None:
    asks = (AgentState.NEEDS_PERMISSION, AgentState.NEEDS_ANSWER)
    assert OPENCODE.classify(above + SCREENS[name], width=100).state not in asks
    assert OPENCODE.classify(f"{above}     A made-up answer.\n", width=100).state not in asks


RAN = "  ┃\n  ┃  $ rm made-up-old.txt\n  ┃\n  ┃  (no output)\n  ┃\n\n     A made-up answer.\n\n"


@pytest.mark.parametrize(
    ("name", "asked"),
    [
        ("command-100x45", "$ echo made-up > made-up.txt"),
        ("command-45x13", "$ echo made-up > made-up.txt"),
        ("edit-100x45", "→ Edit made.txt"),
        ("edit-45x45", "→ Edit made.txt"),
        ("fetch-100x45", "% WebFetch https://example.com/made-up"),
    ],
)
@pytest.mark.parametrize("above", ["", RAN], ids=["alone", "under a command that ran"])
def test_a_permission_says_what_it_asks_not_what_ran(name: str, asked: str, above: str) -> None:
    assert OPENCODE.classify(above + SCREENS[name], width=width(name)).detail == asked


@pytest.mark.parametrize("name", OWNERS)
def test_what_ran_is_not_what_the_owner_is_asked(name: str) -> None:
    assert "$ rm" not in (OPENCODE.classify(RAN + SCREENS[name], width=width(name)).detail or "")


@pytest.mark.parametrize("name", DIALOGS)
def test_nothing_is_picked_for_the_owner(name: str) -> None:
    """Auto-approve is not offered for it: its choices are not read off the screen."""
    assert OPENCODE.config.auto_approve_states == []
    assert OPENCODE.classify(SCREENS[name], width=width(name)).menu is None


def test_a_dialog_in_a_wide_pane_has_the_sidebar_beside_it() -> None:
    lines = rows("command-160x45")
    at = next(i for i, line in enumerate(lines) if "△ Permission" in line)
    lines[at] = lines[at].ljust(120) + "LSPs are disabled"
    assert OPENCODE.classify("\n".join(lines), width=160).state == AgentState.NEEDS_PERMISSION


def test_the_sample_of_before_reads_as_before() -> None:
    found = OPENCODE.classify(screens.OPENCODE_PERMISSION)
    assert (found.state, found.detail) == (AgentState.NEEDS_PERMISSION, "$ ls -la")


@pytest.mark.parametrize("line", ["△ Permission required", "1. a", "esc dismiss", "$ a", "Confirm   Cancel"])
def test_many_lines_like_a_dialog_s_are_read_at_once(line: str) -> None:
    """A pattern that runs out of time rests, and a real dialog read meanwhile is not known."""
    found = []
    for _ in range(3):
        started = time.perf_counter()
        OPENCODE.classify(f"  ┃  {line}\n" * 400 + "  x", width=100)
        found.append(time.perf_counter() - started)
    assert min(found) < 0.05
