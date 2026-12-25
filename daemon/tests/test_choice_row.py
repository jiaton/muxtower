"""The last choice of a dialog drawn between two rules ("❯ 4. Chat about this") looks like the input box with a draft in
it. The list it goes on with tells, whatever footer is under it (`Runtime._choice_row`); and a draft under a reply's own
list is still a draft."""

import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.hooks.events import HookEvent
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import screens
from tests.fakes import FakeTmux, drawn_width
from tests.screen_proof import redrawn
from tests.test_quoted_permission import pressed
from tests.test_submit import Clock, after, box, given_up, launch, send

WIDTH = drawn_width(screens.ASK_CHAT_ABOUT_THIS)
RULE = "─" * WIDTH
OWN = screens.ASK_CHAT_ABOUT_THIS.rstrip().splitlines()[-1]
ON_ROW = screens.ASK_CHAT_ABOUT_THIS.replace("❯ 1. ", "  1. ").replace("  4. Chat", "❯ 4. Chat")
FEET = {
    "its own": OWN,
    "a new hint in it": OWN.replace(" · Esc", " · f2 to see more · Esc"),
    "a new hint at its end": f"{OWN} · ctrl+x q to do a new thing",
    "not drawn yet": "",
}
CHOICES = ["1", "2", "3", "4"]
STATUS = "  ⏵⏵ auto mode on (shift+tab to cycle)"


@pytest.fixture
def clock(app: FastAPI) -> Clock:
    fake = Clock()
    app.state.terminal.submits.clock = fake
    return fake


def on_row(foot: str) -> str:
    return ON_ROW.replace(OWN, FEET[foot]).rstrip() + "\n"


def drafted(above: str, draft: str) -> str:
    return f"{above}\n{RULE}\n❯ {draft}\n{RULE}\n{STATUS}\n"


REPLY = "● Three things are left:\n\n  1. The upload\n  2. The retry\n  3. The docs\n"


@pytest.mark.parametrize("width", [45, WIDTH, 120])
@pytest.mark.parametrize("above", ["", "● Earlier reply.\n\n"])
@pytest.mark.parametrize("foot", FEET)
def test_a_question_with_the_cursor_on_its_last_row_is_never_idle(foot: str, above: str, width: int) -> None:
    screen = above + on_row(foot)
    screen = screen if width == WIDTH else redrawn(screen, width)
    fresh = load_runtimes(None)["claude-code"]
    found = fresh.classify(screen, width=width)
    assert found.state == AgentState.NEEDS_ANSWER and not found.cut and found.box_shown is False
    assert [o.key for o in found.options] == CHOICES and found.menu is not None and found.menu.cursor == 3
    assert fresh.box_state((screen, None)) is BoxState.NOT_KNOWN and fresh.typed_text(screen) is None


@pytest.mark.parametrize("draft", ["4. more", "4. more\n  and more"])
def test_a_draft_that_goes_on_with_a_reply_s_list_is_a_draft(draft: str) -> None:
    fresh = load_runtimes(None)["claude-code"]
    screen = drafted(REPLY, draft)
    assert fresh.classify(screen, width=WIDTH).state == AgentState.IDLE
    assert fresh.box_state((screen, None)) is BoxState.TAKEN


@pytest.mark.parametrize("draft", ["5. more", "1. more", "3. more"])
@pytest.mark.parametrize(
    "above", [REPLY, REPLY.partition("\n\n")[2], "● Done.\n", ON_ROW.partition(RULE + "\n  4.")[0]]
)
def test_a_number_that_goes_on_with_no_list_is_a_draft(above: str, draft: str) -> None:
    fresh = load_runtimes(None)["claude-code"]
    assert fresh.box_state((drafted(above, draft), None)) is BoxState.TAKEN


def test_words_between_the_list_and_the_box_make_it_a_draft() -> None:
    fresh = load_runtimes(None)["claude-code"]
    above = REPLY.partition("\n\n")[2]
    assert fresh.box_state((drafted(f"{above}\nWhich one first?\n", "4. more"), None)) is BoxState.TAKEN


@pytest.mark.parametrize("lines", [0, 60])
def test_with_neither_the_dialog_s_top_nor_an_item_no_choice_is_offered(
    app: FastAPI, tmux: FakeTmux, lines: int
) -> None:
    """A long reply's end over a draft, or a question taller than the pane."""
    said = "".join(f"  word {n}\n" for n in range(lines))
    screen = drafted(said + "\n" * bool(said) + REPLY.partition("\n\n")[2], "4. more")
    fresh = load_runtimes(None)["claude-code"]
    found = fresh.classify(screen, width=WIDTH)
    assert found.state in APPROVABLE_STATES and found.options == [] and found.cut
    assert fresh.parse_menu(screen) is None and not found.live_choices
    assert pressed(app, tmux, screen, [HookEvent(hook_event_name="PermissionRequest", tool_name="Bash")])[0].sent == []


def test_no_choice_is_approved_there_and_it_can_be_denied(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = drafted(REPLY.partition("\n\n")[2], "4. more")
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    for body in ({}, {"option": "1"}):
        assert client.post(f"/v1/sessions/{record.id}/approve", json=body, headers=auth).status_code == 409
    assert pane.sent == []
    assert client.post(f"/v1/sessions/{record.id}/deny", headers=auth).status_code == 200


def test_a_question_whose_top_is_off_the_screen_keeps_its_choices_by_its_footer() -> None:
    """The dialog's own footer tells it from a draft."""
    screen = "\n".join(on_row("its own").splitlines()[1:]) + "\n"
    found = load_runtimes(None)["claude-code"].classify(screen, width=WIDTH)
    assert found.state == AgentState.NEEDS_ANSWER and [o.key for o in found.options] == CHOICES and not found.cut


@pytest.mark.parametrize("foot", FEET)
def test_the_row_is_never_a_message_of_muxtower_s_own_still_in_the_box(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    clock: Clock,
    foot: str,
) -> None:
    """Its Enter would be pressed again, which picks the choice."""
    sid, pane = launch(client, auth, tmux, tmp_path)
    send(client, auth, sid, "4. Chat about this")
    pane.screen = box("4. Chat about this")
    given_up(app, clock)
    assert client.get(f"/v1/sessions/{sid}", headers=auth).json()["unsent"] is not None
    pane.sent.clear()
    pane.screen = on_row(foot)
    record = app.state.sessions.record(sid)
    app.state.terminal.submits.push(record, app.state.sessions.runtime_of(record))
    after(app, clock, 2.0)
    assert pane.sent == []


@pytest.mark.parametrize("foot", FEET)
@pytest.mark.parametrize(("event", "tool"), [("PermissionRequest", "Bash"), ("PreToolUse", "AskUserQuestion")])
def test_a_hook_s_prompt_stands_while_the_cursor_is_on_the_row(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, event: str, tool: str, foot: str
) -> None:
    """An input box that shows for 10 s ends it."""
    real, passed = time.monotonic, 0.0
    monkeypatch.setattr(time, "monotonic", lambda: real() + passed)
    _, state = pressed(app, tmux, on_row(foot), [HookEvent(hook_event_name=event, tool_name=tool)])
    [record] = app.state.sessions.repo.list()
    for _ in range(15):
        assert state in (AgentState.NEEDS_ANSWER, AgentState.NEEDS_PERMISSION)
        passed += 1.0
        app.state.monitor.tick()
        state = app.state.sessions.get(record.id).state
    assert state in (AgentState.NEEDS_ANSWER, AgentState.NEEDS_PERMISSION)
