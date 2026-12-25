"""A pane made smaller, before Codex draws it again (`codex_resized_captures.py`): what shows is the end of the owner's
draft, the line it opens with above the screen. The dialog it quotes is none, and no key goes into the draft. Told by
the text cursor: Codex shows it where one types and hides it in a dialog of choices, whatever the words say."""

from dataclasses import asdict

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.spec import BoxState, load_runtimes
from muxtower.terminal.models import SendInput
from tests import codex_captures, codex_resized_captures, screens
from tests.fakes import FakeTmux
from tests.test_codex_quoted_approval import Auto

RUNTIMES = load_runtimes(None)
CODEX = RUNTIMES["codex"]
RESIZED = {k: v for k, v in vars(codex_resized_captures).items() if k.isupper()}
DIALOGS = {
    k: v
    for module in (screens, codex_captures)
    for k, v in vars(module).items()
    if k.isupper()
    and isinstance(v, str)
    and (module is codex_captures or k.startswith("CODEX"))
    and k != "CODEX_QUOTED_CHOICES"  # a draft's, with no line that says so
    and CODEX.classify(v).state in APPROVABLE_STATES
}
TYPED = [k for k in DIALOGS if "NOTES" in k]  # a question with its notes open: typed in, so the cursor shows


def width_of(name: str) -> int:
    return 45 if name.startswith("NARROWER") else 100


def test_the_recordings_show_no_line_the_draft_opens_with() -> None:
    assert len(RESIZED) == 30
    for name, screen in RESIZED.items():
        lines = screen.rstrip("\n").split("\n")
        assert not any(line.startswith("›") for line in lines), name
        assert ("default · ~/" in lines[-1]) != name.startswith(("CUT", "SAME")), name


@pytest.mark.parametrize("name", RESIZED)
def test_the_end_of_a_draft_offers_nothing(name: str) -> None:
    found = CODEX.classify(RESIZED[name], width=width_of(name), cursor=True)
    assert (found.state, found.options, found.quoted) == (AgentState.IDLE, [], True)
    assert CODEX.box_state((RESIZED[name], None)) == BoxState.NOT_KNOWN


def shown(app: FastAPI, tmux: FakeTmux, screen: str, width: int, cursor: bool | None) -> Auto:
    auto = Auto(app, tmux)
    auto.pane.screen, auto.pane.width, auto.pane.cursor_shown = screen, width, cursor
    app.state.monitor.tick()
    return auto


@pytest.mark.parametrize("strict", [True, False])
@pytest.mark.parametrize("name", RESIZED)
def test_no_approval_of_the_owner_s_types_into_it(app: FastAPI, tmux: FakeTmux, name: str, strict: bool) -> None:
    auto = shown(app, tmux, RESIZED[name], width_of(name), True)
    with pytest.raises(Conflict):
        auto.approver.approvals.approve(auto.sid, None, strict)
    assert auto.pane.sent == []


@pytest.mark.parametrize("hook", [None, "PermissionRequest"])
@pytest.mark.parametrize("name", RESIZED)
def test_auto_approve_presses_nothing(app: FastAPI, tmux: FakeTmux, name: str, hook: str | None) -> None:
    auto = shown(app, tmux, RESIZED[name], width_of(name), True)
    if hook:
        auto.hook(hook, "mcp__madeup__note")
    assert auto.look(RESIZED[name]) == []


@pytest.mark.parametrize("enter", [True, False], ids=["enter", "no enter"])
@pytest.mark.parametrize("unseen_ok", [None, True], ids=["", "sent anyway"])
@pytest.mark.parametrize("name", RESIZED)
def test_a_message_waits_and_is_not_typed_into_it(
    app: FastAPI, tmux: FakeTmux, name: str, unseen_ok: bool | None, enter: bool
) -> None:
    auto, directory = shown(app, tmux, RESIZED[name], width_of(name), True), app.state.directory
    message = SendInput(text="a made-up message", enter=enter, box_unseen_ok=unseen_ok)
    assert directory.send_if_no_dialog(auto.sid, message) is False
    assert directory.send_or_hold(auto.sid, message) is True
    app.state.monitor.tick()
    [held] = directory._held[auto.sid]
    with pytest.raises(Conflict, match="it shows a dialog"):
        directory.send_held(auto.sid, held, box_unseen_ok=bool(unseen_ok))
    assert list(directory._held[auto.sid]) == [held]
    assert auto.pane.sent == []


def type_now(app: FastAPI, auto: Auto, enter: bool) -> tuple[int, str]:
    """What a device is told that has a message held there, and types it into the dialog."""
    _, token = app.state.tokens.create("a phone")
    client, auth = TestClient(app), {"Authorization": f"Bearer {token}"}
    url = f"/v1/sessions/{auto.sid}"
    assert client.post(f"{url}/input", json={"text": "hello", "enter": enter}, headers=auth).status_code == 202
    [held] = app.state.directory._held[auto.sid]
    said = client.post(f"{url}/held-inputs/{held}/type-now", params={"box_unseen_ok": True}, headers=auth)
    assert list(app.state.directory._held.get(auto.sid, {})) == ([] if said.status_code == 204 else [held])
    return said.status_code, said.json()["detail"] if said.content else ""


@pytest.mark.parametrize("enter", [True, False], ids=["enter", "no enter"])
@pytest.mark.parametrize("name", RESIZED)
def test_a_held_message_is_not_typed_into_it_as_into_a_dialog(
    app: FastAPI, tmux: FakeTmux, name: str, enter: bool
) -> None:
    auto = shown(app, tmux, RESIZED[name], width_of(name), True)
    assert type_now(app, auto, enter) == (409, "there is no dialog to type into")
    assert auto.pane.sent == []


@pytest.mark.parametrize("cursor", [False, None], ids=["hidden", "not known"])
@pytest.mark.parametrize("name", RESIZED)
def test_with_no_cursor_shown_it_is_typed_as_into_a_dialog(
    app: FastAPI, tmux: FakeTmux, name: str, cursor: bool | None
) -> None:
    auto = shown(app, tmux, RESIZED[name], width_of(name), cursor)
    assert type_now(app, auto, True)[0] == 204
    assert auto.pane.sent == [("text", "hello"), ("key", "Enter")]


@pytest.mark.parametrize("name", DIALOGS)
def test_and_into_a_real_dialog(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    auto = shown(app, tmux, DIALOGS[name], 45 if "45X" in name else 100, name in TYPED)
    status, said = type_now(app, auto, True)
    if name == "CODEX_FIRST_SIGN_IN":
        assert (status, said) == (409, "a message held during a login waits until that is over")
        assert auto.pane.sent == []
    else:
        assert status == 204 and auto.pane.sent == [("text", "hello"), ("key", "Enter")]


def test_a_hook_that_waits_brings_the_quoted_choices_back_neither(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hook's prompt that no rule knows may be answered by the list on the screen, but not by a draft's."""
    monkeypatch.setattr("muxtower.approval.service.HOOK_ONLY_SETTLE_SECONDS", 0.0)
    auto = shown(app, tmux, codex_resized_captures.SAME_TOOL, 100, True)
    auto.hook("PermissionRequest", "mcp__madeup__note")
    with pytest.raises(Conflict):
        auto.approver.approvals.approve(auto.sid, "1")
    assert auto.pane.sent == []


def test_the_same_words_with_the_cursor_hidden_are_the_dialog(app: FastAPI, tmux: FakeTmux) -> None:
    tool, question = codex_resized_captures.SAME_TOOL, codex_resized_captures.SAME_QUESTION
    assert question.rstrip() == screens.CODEX_QUESTION.rstrip()
    assert codex_captures.MCP_100X45.rstrip().endswith("\n\n\n" + tool.rstrip())
    assert len(CODEX.classify(question, width=100, cursor=False).options) == 3
    auto = shown(app, tmux, tool, 100, False)
    assert auto.look(tool) == [("key", "Enter")]


def test_there_are_real_dialogs_to_try() -> None:
    assert len(DIALOGS) > 55 and len(TYPED) == 8


@pytest.mark.parametrize("above", ["", "  the end of a reply\n  and one more line\n\n"], ids=["alone", "reply"])
@pytest.mark.parametrize("name", DIALOGS)
def test_a_real_dialog_reads_as_before(name: str, above: str) -> None:
    """Hidden, as it is there; shown, where its notes are typed; not known, on a tmux that does not say."""
    screen = above + DIALOGS[name]
    for width in (45 if "45" in name else 100, None):
        before = asdict(CODEX.classify(screen, width=width))
        now = asdict(CODEX.classify(screen, width=width, cursor=name in TYPED))
        del before["slowest"], now["slowest"]
        assert now == before


@pytest.mark.parametrize("name", ["DRAFT_100X45", "REPLY_COMMAND_100X45", "REPLY_TOOL_45X13"])
def test_the_box_and_what_the_agent_does_read_the_same_with_the_cursor_shown(name: str) -> None:
    for screen in (getattr(codex_captures, name), screens.CODEX_WORKING, screens.CODEX_ERROR, screens.CODEX_IDLE):
        before, now = CODEX.classify(screen, width=100), CODEX.classify(screen, width=100, cursor=True)
        assert (now.state, now.rule, now.box_shown) == (before.state, before.rule, before.box_shown)


@pytest.mark.parametrize("runtime", [name for name in RUNTIMES if name != "codex"])
def test_no_other_agent_is_read_by_it(runtime: str) -> None:
    found = RUNTIMES[runtime]
    assert found.layout is None or not found.layout.dialogs_hide_cursor
    for cursor in (True, False):
        assert found.classify(screens.PERMISSION, cursor=cursor) == found.classify(screens.PERMISSION)
