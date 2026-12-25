"""A prompt is told of once however wide its pane is (a phone opens it), and another one is told of all the same.
Counted through the monitor, on dialogs as Claude Code draws them."""

import pytest
from fastapi import FastAPI

from muxtower.hooks.events import HookEvent, HookResult
from muxtower.sessions.live import is_live
from tests import dialog_captures, named_captures
from tests.fakes import FakeTmux, drawn_width
from tests.test_approval import Clocked
from tests.test_part_dialog import permission
from tests.test_question_auto_approve import GENERIC

NOTE = "cat > note.txt <<'EOF'"
FETCHED = "WebFetch", {"url": "https://example.com/", "prompt": "What is it?"}
WRITTEN = "Write", {"file_path": "new.txt", "content": "made up"}
# Each with the hook of its own call, and what another of its kind has instead.
KINDS = {
    "BASH": ("Bash", {"command": NOTE, "description": "Write a made-up note"}, "echo made-up", "echo more"),
    "BASHPLAIN": (
        "Bash",
        {"command": "touch made-up.txt", "description": "Make a made-up file"},
        "touch made-up.txt",
        "touch b.txt",
    ),
    "EDIT": ("Edit", {"file_path": "made.txt", "old_string": "one", "new_string": "two"}, "made.txt", "more.txt"),
    "WRITE": (*WRITTEN, "new.txt", "old.txt"),
    "FETCH": (*FETCHED, "example.com", "example.org"),
    "MCP": ("mcp__madeup__note", {"text": "a made-up note"}, "a made-up note", "a second note"),
    "NAME44": (*FETCHED, "example.com", "example.org"),
    "NAME70": (*WRITTEN, "new.txt", "old.txt"),
}  # fmt: skip
SEARCH = "a made-up query", "a second query"


def capture(kind: str, width: int) -> str:
    text = getattr(named_captures, f"{kind}_{'120X40' if width == 120 else '45X45'}")
    assert isinstance(text, str)
    return text


class Counted(Clocked):
    def show(self, screen: str, width: int | None = None) -> int:
        self.pane.screen, self.pane.width = screen, width
        for _ in range(2):  # the second look: it is held
            assert self.look(1) == "needs_permission"
        return self.raised


@pytest.fixture
def session(app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch) -> Counted:
    return Counted(app, tmux, monkeypatch)


@pytest.mark.parametrize("hooked", [False, True], ids=["no hook", "its own hook"])
@pytest.mark.parametrize("kind", list(KINDS))
def test_one_prompt_rings_once_at_any_width(session: Counted, kind: str, hooked: bool) -> None:
    if hooked:
        tool, asked, *_ = KINDS[kind]
        event = HookEvent(hook_event_name="PermissionRequest", tool_name=tool, tool_input=asked)
        assert session.app.state.sessions.apply_hook(session.sid, "t", event) == HookResult.ATTENTION
        session.raised = 1
    assert [session.show(capture(kind, width), width) for width in (120, 45, 120, 45)] == [1, 1, 1, 1]


def test_one_search_rings_once_at_any_width(session: Counted) -> None:
    both = dialog_captures.SEARCH, dialog_captures.SEARCH_PHONE
    assert [session.show(s, drawn_width(s)) for s in both * 2] == [1, 1, 1, 1]


@pytest.mark.parametrize("widths", [(120, 45), (45, 120), (120, 120)])
@pytest.mark.parametrize("kind", list(KINDS))
def test_another_of_its_kind_rings_at_any_width(session: Counted, kind: str, widths: tuple[int, int]) -> None:
    *_, one, other = KINDS[kind]
    second = capture(kind, widths[1])
    assert one in second
    assert session.show(capture(kind, widths[0]), widths[0]) == 1
    assert session.show(second.replace(one, other), widths[1]) == 2


def test_another_search_rings_at_another_width(session: Counted) -> None:
    wide, phone = dialog_captures.SEARCH, dialog_captures.SEARCH_PHONE
    second = phone.replace("made-up query", "second query")
    assert second != phone
    assert session.show(wide, drawn_width(wide)) == 1
    assert session.show(second, drawn_width(phone)) == 2


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (permission("rm -rf build"), permission("rm -rf build/ dist/")),
        (permission("rm -rf build/ dist/"), permission("rm -rf build")),
        (GENERIC, GENERIC.replace("notes.md", "notes.md.old")),
    ],
)
def test_one_that_says_more_than_the_last_is_another(session: Counted, first: str, second: str) -> None:
    assert [session.show(first), session.show(second)] == [1, 2]


def test_a_second_prompt_read_half_drawn_rings_once_it_is_up(session: Counted, monkeypatch: pytest.MonkeyPatch) -> None:
    first, second = permission("make one"), permission("make two")
    assert session.show(first) == 1
    drawn = [False]
    monkeypatch.setattr("muxtower.sessions.live.is_live", lambda c: drawn[0] and is_live(c))
    assert session.show(second) == 1
    drawn[0] = True
    session.pane.screen = second + "\n"
    assert session.show(second + "\n") == 2
    assert session.show(second) == 2


def test_the_first_prompt_back_after_a_half_drawn_reading_does_not_ring(
    session: Counted, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = permission("make one")
    assert session.show(first) == 1
    monkeypatch.setattr("muxtower.sessions.live.is_live", lambda c: False)
    assert session.show(permission("make two")) == 1
    monkeypatch.undo()
    assert session.show(first) == 1


def test_a_hook_that_tells_of_a_prompt_read_half_drawn_rings_once(
    session: Counted, monkeypatch: pytest.MonkeyPatch
) -> None:
    second = permission("make two", "Build it")
    assert session.show(permission("make one")) == 1
    with monkeypatch.context() as half:
        half.setattr("muxtower.sessions.live.is_live", lambda c: False)
        assert session.show(second) == 1
        session.hook("PostToolUse")
        session.hook("PermissionRequest", "make two", "Build it")
        assert session.raised == 2
    assert session.show(second) == 2
