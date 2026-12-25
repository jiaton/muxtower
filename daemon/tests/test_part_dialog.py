"""A dialog whose top is off the screen (resized, or taller than the pane) is told from another, and told of once."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Classification, load_runtimes
from muxtower.sessions.live import HookState, ScreenState, fuller, same_dialog, still_up
from tests import screens
from tests.fakes import FakeTmux
from tests.test_approval import Clocked
from tests.test_question_auto_approve import GENERIC

CLAUDE = load_runtimes(None)["claude-code"]
WIDE = 48
HEAD = screens.PERMISSION.index("   rm -rf build/")


def permission(*command: str) -> str:
    """The sample permission, asking for these lines."""
    asked = "".join(f"   {line}\n" for line in command)
    return screens.PERMISSION.replace("   rm -rf build/\n   Remove the build directory\n", asked)


def bottom(screen: str, rows: int) -> str:
    return "\n".join(screen.rstrip("\n").split("\n")[-rows:]) + "\n"


def read(screen: str, width: int = WIDE) -> Classification:
    found = CLAUDE.classify(screen, width=width)
    assert found.state == AgentState.NEEDS_PERMISSION
    return found


LONG = [f"echo step {n}" for n in range(1, 9)]
A = permission(*LONG, "echo done")
B = permission("make release", "echo done")  # it ends as A does
OTHER = permission(*LONG, "echo all of it")
SHORT, BARE = 6, 5  # rows that show the command's last line; that show none of it


def test_the_samples_show_what_they_should() -> None:
    whole, part, bare = read(A), read(bottom(A, SHORT)), read(bottom(A, BARE))
    assert not whole.part and whole.detail and whole.asks and "echostep1" in whole.asks[0]
    assert part.part and part.detail is None and part.asks and part.asks[0] == "echodone"
    assert bare.part and bare.asks and bare.asks[0] == "" and bare.asks[1] == whole.asks[1]
    assert [o.key for o in whole.options] == [o.key for o in part.options] == [o.key for o in bare.options]


def test_a_dialog_resized_or_with_its_cursor_moved_is_the_same() -> None:
    moved = A.replace(" ❯ 1. Yes\n   2.", "   1. Yes\n ❯ 2.")
    assert same_dialog(read(A), read(A, 200)) and read(A, 200).part
    assert same_dialog(read(A), read(bottom(moved, SHORT))) and same_dialog(read(bottom(A, SHORT)), read(A))
    hinted = read(bottom(A, SHORT) + "\n Esc to cancel · Tab to amend\n")  # drawn so now; another rule
    assert hinted.rule != read(A).rule and hinted.part and same_dialog(read(A), hinted)


def test_two_tall_dialogs_are_two() -> None:
    assert not same_dialog(read(bottom(A, SHORT)), read(bottom(OTHER, SHORT)))
    assert not same_dialog(read(A), read(bottom(OTHER, SHORT)))


def test_a_question_alone_proves_nothing() -> None:
    bare = read(bottom(A, BARE))
    assert same_dialog(bare, read(bottom(A, BARE)))
    assert not same_dialog(read(A), bare) and not same_dialog(bare, read(bottom(A, SHORT)))


def test_the_fullest_reading_is_what_the_next_is_compared_with() -> None:
    whole, part, other = read(A), read(bottom(A, SHORT)), read(B)
    assert same_dialog(whole, part) and same_dialog(part, other)  # step by step it would turn into the other
    kept = fuller(whole, part)
    assert kept is whole and not same_dialog(kept, other)
    seen = ScreenState(part, "", since=10, read_at=11, dialog=kept)
    assert still_up(seen, part, None) and not still_up(seen, other, None)


def test_a_hook_that_asked_since_makes_it_another_though_both_end_alike() -> None:
    part = read(bottom(A, SHORT))
    seen = ScreenState(part, "", since=10, read_at=11)
    asked = HookState(AgentState.NEEDS_PERMISSION, at=12, tool_name="Bash", detail="make release")
    assert still_up(seen, read(bottom(B, SHORT)), None)
    assert not still_up(seen, read(bottom(B, SHORT)), asked)
    assert still_up(ScreenState(part, "", since=10, read_at=13), part, asked)  # it asked for the one read since


def test_a_permission_resized_under_working_hooks_rings_once(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    session.pane.screen = A
    assert session.look(0.5) == "needs_permission" and session.raised == 1
    for shown in (bottom(A, SHORT), A, bottom(A, SHORT)):
        session.hook("PostToolUse")
        session.pane.screen = shown
        session.look(0.5)
        assert session.look(4.5) == "needs_permission"
    assert session.raised == 1


def test_another_permission_after_one_resized_rings_too(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    for shown in (A, bottom(A, SHORT)):
        session.pane.screen = shown
        assert session.look(0.5) == "needs_permission"
    session.hook("PostToolUse")  # A is answered, and B drawn before the next look
    session.pane.screen = B
    session.look(0.5)
    assert session.look(4.5) == "needs_permission" and session.raised == 2


def test_a_permission_told_by_its_hook_then_shown_without_its_top_rings_once(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    session.hook("PermissionRequest", "\n".join([*LONG, "echo done"]), "")
    assert session.raised == 1
    session.pane.screen = bottom(A, SHORT)
    session.look(0.5)
    session.hook("PostToolUse")
    session.look(0.5)
    assert session.look(4.5) == "needs_permission" and session.raised == 1


def test_an_unknown_top_stays_unknown_on_the_card(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    session.pane.screen = A
    session.look(0.5)
    pending = app.state.sessions.live[session.sid].effective.pending
    assert pending is not None and pending.detail and "echo step 1" in pending.detail
    session.pane.screen = bottom(A, SHORT)
    session.look(0.5)
    pending = app.state.sessions.live[session.sid].effective.pending
    assert pending is not None and pending.detail is None and pending.tool_name is None and len(pending.options) == 3


CUT = """● It asked before:

  Which one?
  ❯ 1. The old one
    2. The older one

● Now this.

  ❯ 7. Keep the last branch
    8. Type something

  Enter to select · ↑/↓ to navigate · Esc to cancel
"""


def test_no_choice_is_picked_on_a_dialog_whose_choices_are_not_all_on_the_screen(
    app: FastAPI, tmux: FakeTmux, client: TestClient, auth: dict[str, str]
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen = CUT
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    pending = app.state.sessions.live[record.id].effective.pending
    assert pending is not None and pending.options == []  # never the older list's
    for body in ({}, {"option": "1"}, {"option": "7"}):
        said = client.post(f"/v1/sessions/{record.id}/approve", json=body, headers=auth)
        assert said.status_code == 409 and "answer it on the screen" in said.text, body
    assert pane.sent == []
    assert client.post(f"/v1/sessions/{record.id}/deny", headers=auth).status_code == 200  # it picks none
    assert pane.sent == [("key", "Escape")]


def test_a_hook_s_prompt_stands_over_a_dialog_cut_short(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    session.hook("PermissionRequest")
    session.pane.screen = CUT
    session.look(5)
    assert session.look(60) == "needs_permission"  # it does not count as the input box being back
    pending = app.state.sessions.live[session.sid].effective.pending
    assert pending is not None and pending.tool_name == "Bash" and "rm -rf build/" in (pending.detail or "")
    assert pending.options == []


EDIT = GENERIC.replace(" Edit file\n", " Edit file\n notes.md\n 1 - one\n 1 + two\n")


@pytest.mark.parametrize(
    "second",
    [EDIT.replace("notes.md", "other.md"), EDIT.replace("+ two", "+ three"), GENERIC.replace("notes.md", "other.md")],
    ids=["another file", "another change of the same file", "only its question differs"],
)
def test_a_second_edit_right_after_a_first_rings_too(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, second: str
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    session.pane.screen = GENERIC if "+ " not in second else EDIT
    assert session.look(0.5) == "needs_permission" and session.raised == 1
    session.hook("PostToolUse")  # the first is answered, and the second drawn before the next look
    session.pane.screen = second
    session.look(0.5)
    assert session.look(4.5) == "needs_permission" and session.raised == 2


def test_one_edit_rings_once_with_its_cursor_moved_and_output_above_it(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    moved = EDIT.replace(" ❯ 1. Yes\n   2.", "   1. Yes\n ❯ 2.")
    spinning = [f"✻ Working… ({n}s)\n" + EDIT for n in (3, 4)]  # another part of the screen, drawn again
    for shown in (EDIT, moved, "● Read(made-up.txt)\n" + moved, *spinning, EDIT):
        session.hook("PostToolUse")
        session.pane.screen = shown
        session.look(0.5)
        assert session.look(4.5) == "needs_permission"
    assert session.raised == 1


SECONDS = {
    "a command": (permission("make one"), permission("make two")),
    "an edit": (GENERIC, GENERIC.replace("notes.md", "other.md")),
}


@pytest.mark.parametrize("kind", list(SECONDS))
def test_another_dialog_with_nothing_seen_between_rings_once(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    for told, shown in enumerate(SECONDS[kind], 1):
        session.pane.screen = shown
        for held in (shown, "● Read(made-up.txt)\n" + shown, "✻ Working… (4s)\n" + shown, shown):
            session.pane.screen = held
            assert session.look(1) == "needs_permission"
            assert session.raised == told


def test_one_dialog_held_never_rings_again_however_much_of_it_shows(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    for shown in (A, bottom(A, SHORT), A, A.replace(" ❯ 1. Yes\n   2.", "   1. Yes\n ❯ 2."), A) * 2:
        session.pane.screen = shown
        assert session.look(1) == "needs_permission"
    assert session.raised == 1


def test_a_second_one_its_hook_told_of_rings_once(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    session.pane.screen = SECONDS["a command"][0]
    session.look(1)
    session.hook("PostToolUse")
    session.hook("PermissionRequest", "make two", "")
    assert session.raised == 2
    session.pane.screen = SECONDS["a command"][1]
    for _ in range(3):
        assert session.look(1) == "needs_permission"
    assert session.raised == 2


def test_choices_quoted_in_output_as_it_is_written_ring_no_more_than_once(
    app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = Clocked(app, tmux, monkeypatch)
    for command in ("make one", "make two", "make three"):
        session.pane.screen = permission(command) + "\n" + screens.IDLE_BOX
        session.look(1)
    assert session.raised <= 1
