"""Antigravity's trust prompt: the owner picks from the app, when both choices are clear.
Only the owner can answer. An incomplete prompt still means trust. Made-up screens."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.models import UpdateSession
from muxtower.terminal.models import SendInput
from tests import screens
from tests.fakes import FakeTmux
from tests.screen_proof import redrawn
from tests.test_agent_started_notify import Hub
from tests.test_ended_notice import Ended, close
from tests.test_label_enter import Listed
from tests.test_trust_owner_only import call

AGY = load_runtimes(None)["antigravity"]
TRUST = screens.AGY_TRUST
LABELS = ["Yes, I trust this folder", "No, exit"]
QUESTION = TRUST.split("\n")[0]
FOOTER = TRUST.split("\n")[-1]


def on(label: str) -> str:
    return TRUST if label == LABELS[0] else TRUST.replace("> Yes", "  Yes").replace("  No", "> No")


def drawn(text: str, width: int) -> str:
    return redrawn(text + "\n", width).rstrip("\n")


def at_word(text: str, width: int) -> str:
    """Wrapped between words, the rest at the edge."""
    out: list[str] = []
    for line in text.split("\n"):
        while len(line) > width and (cut := line.rfind(" ", 3, width + 1)) > 0:
            out, line = [*out, line[:cut]], line[cut + 1 :]
        out.append(line)
    return "\n".join(out)


@pytest.mark.parametrize("wrap", [drawn, at_word])
@pytest.mark.parametrize("cursor", LABELS)
@pytest.mark.parametrize("known", [True, False])
def test_told_at_any_width_with_its_choices_wherever_they_are_whole(
    wrap: Callable[[str, int], str], cursor: str, known: bool
) -> None:
    whole = max(len(label) for label in LABELS) + 2
    for width in range(20, 121):
        found = AGY.classify(wrap(on(cursor), width), width=width if known else None)
        assert found.state == AgentState.NEEDS_TRUST, width
        assert [o.label for o in found.options] == (LABELS if width >= whole else []), width
        assert found.menu is None or found.menu.cursor == LABELS.index(cursor)
        assert AGY.choose_option(found.state, found.options) is None  # the owner's alone


NOT_SURE = {
    "a choice not known, first": TRUST.replace("> Yes", "  Trust its parent too\n> Yes"),
    "between": TRUST.replace("  No, exit", "  Trust its parent too\n  No, exit"),
    "last": TRUST.replace("  No, exit", "  No, exit\n  Trust its parent too"),
    "a line under each": TRUST.replace("folder\n", "folder\n  It can run what is in it\n").replace(
        "exit\n", "exit\n  Closes the agent\n"
    ),
    "longer yes": TRUST.replace("this folder", "this folder and its parent"),
    "longer no": TRUST.replace("No, exit", "No, exit and remember"),
    "two cursors": TRUST.replace("  No", "> No"),
    "none": TRUST.replace("> Yes", "  Yes"),
    "one choice so far": f"{QUESTION}\n\n> Yes, I trust this folder\n\n{FOOTER}",
    "no footer yet": TRUST.removesuffix("\n\n" + FOOTER),
    "its first choice only": f"{QUESTION}\n\n> Yes, I trust this folder",
    "only the two choices": "> Yes, I trust this folder\n  No, exit",
    "only the two choices, second selected": "  Yes, I trust this folder\n> No, exit",
    "only the last choice and footer": TRUST.split("folder\n")[1],
    "its top off a low pane": TRUST.removeprefix(QUESTION + "\n\n"),
}


@pytest.mark.parametrize("width", [None, 80, 40, 30, 24])
@pytest.mark.parametrize("what", NOT_SURE)
def test_one_not_surely_read_is_still_told_as_trust_without_choices(what: str, width: int | None) -> None:
    found = AGY.classify(drawn(NOT_SURE[what], width or 80), width=width)
    assert (found.state, found.options) == (AgentState.NEEDS_TRUST, [])


@pytest.mark.parametrize("read_now", [False, True])
@pytest.mark.parametrize("width", [120, 30, 22])
@pytest.mark.parametrize("what", ["whole", *NOT_SURE])
def test_no_agent_answers_it_and_nothing_goes_in_by_itself(
    app: FastAPI, client: TestClient, tmux: FakeTmux, what: str, width: int, read_now: bool
) -> None:
    _, token = app.state.tokens.create("phone")
    screen = drawn(TRUST if what == "whole" else NOT_SURE[what], width)
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen, pane.width = (screens.AGY_READY, 120) if read_now else (screen, width)
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    if session.can_auto_approve:
        app.state.sessions.update(session.id, UpdateSession(auto_approve=True))
    pane.screen, pane.width = screen, width
    said: tuple[tuple[str, dict[str, Any]], ...] = (
        ("approve", {}),
        ("approve", {"option": "1"}),
        ("send_message", {"text": "1"}),
    )
    for tool, arguments in said:
        refused = call(client, token, tool, session_id=session.id, **arguments)
        assert refused["isError"] and "the owner's to answer" in refused["content"][0]["text"], refused
    assert app.state.directory.send_if_no_dialog(session.id, SendInput(text="1", enter=True)) is False
    app.state.monitor.tick()
    app.state.monitor.tick()
    assert pane.sent == []


@pytest.mark.parametrize("width", [120, 40, 26])
@pytest.mark.parametrize(("cursor", "pick", "keys"), [
    (0, "1", ["Enter"]), (0, "2", ["Down", "Enter"]), (1, "1", ["Up", "Enter"]), (1, "2", ["Enter"])])  # fmt: skip
def test_the_owner_picks_and_enter_goes_last(
    app: FastAPI, tmux: FakeTmux, width: int, cursor: int, pick: str, keys: list[str]
) -> None:
    listed = Listed(app, tmux, TRUST, LABELS, width, "agy")
    listed.at = cursor
    listed.draw()
    with pytest.raises(Conflict):
        app.state.approvals.approve(listed.sid, None)  # none is usual
    app.state.approvals.approve(listed.sid, pick)
    assert [key for _, key in listed.pane.sent] == keys


@pytest.mark.parametrize("text", [TRUST, *NOT_SURE.values()])
def test_a_draft_or_a_message_that_quotes_it_is_no_prompt(text: str) -> None:
    said = "\n".join(("> " if i == 0 else "  ") + line for i, line in enumerate(text.split("\n")))
    for quoted in (text, said):
        draft = f"{screens.RULE}\n> {quoted}\n{screens.RULE}\n? for shortcuts"
        for screen in (draft, f"{quoted}\n\n{screens.AGY_READY}"):
            assert AGY.classify(screen).state != AgentState.NEEDS_TRUST


def test_deny_is_not_offered_where_no_key_says_no(app: FastAPI, tmux: FakeTmux) -> None:
    pane = tmux.add_pane("default", "work", "agy")
    declined: list[str] = []
    app.state.directory.declined = lambda asked: declined.append(asked.id)
    quiet = [TRUST, screens.AGY_SIGN_IN, screens.AGY_QUESTION_FORM, "Data Use", "Choose your color scheme:"]
    for screen in quiet:
        pane.screen = screen
        app.state.monitor.tick()
        [session] = app.state.directory.list()
        assert session.pending and session.pending.can_deny is False, screen
        with pytest.raises(Conflict, match="no key"):
            app.state.directory.deny(session.id)
    assert pane.sent == [] and declined == []
    # Even when choices are unreadable the quota dialog explicitly offers "esc Close".
    partial = screens.AGY_QUOTA_DIALOG.replace("  Continue with another available model (/model)\n", "")
    assert AGY.classify(partial).rule == "quota-form"
    for screen in (screens.AGY_EDIT, screens.AGY_QUOTA_DIALOG, partial):
        pane.sent.clear()
        pane.screen = screen
        app.state.monitor.tick()
        [session] = app.state.directory.list()
        assert session.pending and session.pending.can_deny is None
        app.state.directory.deny(session.id)
        assert pane.sent == [("key", "Escape")]


def test_deny_noted_nothing_so_a_later_end_is_told_as_it_is(hub: Hub) -> None:
    ended = Ended(hub)
    made = {"runtime": "antigravity", "cwd": str(hub.tmp_path), "name": "Plan the launch"}
    sid = hub.client.post("/v1/sessions", json=made, headers=hub.auth).json()["id"]
    hub.screen(sid, TRUST)
    assert hub.client.post(f"/v1/sessions/{sid}/deny", headers=hub.auth).status_code == 409
    close(hub, sid)  # "No, exit", as any agent's trust prompt told no
    [(_, (_, body))] = ended.told()
    assert body.startswith("Not started: its folder was not trusted")


@pytest.fixture
def hub(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> Hub:
    return Hub(make_app, tmp_path, tmux)


def test_an_agent_is_never_told_that_an_empty_deny_worked(app: FastAPI, client: TestClient, tmux: FakeTmux) -> None:
    _, token = app.state.tokens.create("phone")
    pane = tmux.add_pane("default", "work", "agy")
    pane.screen = screens.AGY_EDIT
    app.state.monitor.tick()
    [session] = app.state.directory.list()
    pane.screen = TRUST
    said = call(client, token, "deny", session_id=session.id)
    assert said["isError"] and "no key" in said["content"][0]["text"]
    assert not pane.sent
