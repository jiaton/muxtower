"""A side pane Claude Code draws beside the chat (a plugin's: a plan, a list of files), its edge a column of "│".
`side_pane_screens/<what>-<columns>x<rows>.ansi`: real screens of 2.1.358, a CLI alone in a scratch home with a made-up
plugin and a made-up model. Every line of a dialog ends in that edge there, and its choices were not read."""

import re
from pathlib import Path

import pytest
from fastapi import FastAPI

from muxtower.approval.answers import TerminalAnswers
from muxtower.runtimes.cells import cells
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import BoxState, load_runtimes
from tests import dialog_captures
from tests.fakes import FakeTmux
from tests.test_held_persisted import _client

CLAUDE = load_runtimes(None)["claude-code"]
FILES = Path(__file__).with_name("side_pane_screens")
COLOURED = {path.stem: path.read_text().rstrip("\n") for path in sorted(FILES.glob("*.ansi"))}
SCREENS = {name: re.sub(r"\x1b\[[0-9;:]*m", "", text) for name, text in COLOURED.items()}
COMMAND, IDLE = SCREENS["command-160x40"], SCREENS["idle-160x40"]
EDGE = COMMAND.split("\n")[0].index("│")
REPORT = "tab to amend · ctrl+x r to report unwanted prompt · esc to cancel"
YES_NO = ["Yes", "Yes, and always allow access", "Yes, and switch to auto mode", "No"]


def width(name: str) -> int:
    return int(name.rpartition("-")[2].partition("x")[0])


def beside(text: str, at: int = EDGE) -> str:
    """A line of the chat, the pane's edge and its words after it."""
    return f"{text.ljust(at)}│  A made-up step"


def footer(words: str, *under: str) -> str:
    """The command's permission with this footer, and these lines under it."""
    rows = COMMAND.split("\n")
    assert "tab to amend" in rows[-1]
    return "\n".join([*rows[1 + len(under) : -1], beside(f" {words}"), *map(beside, under)])


@pytest.mark.parametrize(
    ("name", "state", "labels"),
    [
        ("command-160x40", AgentState.NEEDS_PERMISSION, YES_NO),
        ("long-330x50", AgentState.NEEDS_PERMISSION, YES_NO),
        ("question-160x40", AgentState.NEEDS_ANSWER, ["Option A", "Option B", "Option C", "Type something else"]),
        ("question-330x50", AgentState.NEEDS_ANSWER, ["Option A", "Option B", "Option C", "Type something else"]),
        ("plan-160x40", AgentState.PLAN_REVIEW, ["Yes, and use auto mode", "Yes, manually approve", "Tell Claude"]),
    ],
)
def test_a_dialog_beside_a_pane_has_its_choices(name: str, state: AgentState, labels: list[str]) -> None:
    found = CLAUDE.classify(SCREENS[name], width=width(name))
    assert found.state == state and len(found.options) == len(labels)
    assert all(option.label.startswith(label) for option, label in zip(found.options, labels, strict=True))
    assert "│" not in (found.detail or "") + repr(found.options)
    assert found.live_choices is (state != AgentState.PLAN_REVIEW)  # a plan's are not, with a pane or without


def test_the_footer_the_owner_met_beside_a_pane() -> None:
    found = CLAUDE.classify(footer(REPORT), width=160)
    assert (found.state, len(found.options)) == (AgentState.NEEDS_PERMISSION, 4)


def test_words_under_the_footer_still_take_the_choices_away() -> None:
    found = CLAUDE.classify(footer(REPORT, "", " More made-up words of a reply."), width=160)
    assert not found.options


def test_a_permission_beside_a_pane_is_approved(app: FastAPI, tmux: FakeTmux) -> None:
    client, auth = _client(app)
    pane = tmux.add_pane("default", "work", "claude")
    pane.screen, pane.width = footer(REPORT), 160
    app.state.monitor.tick()
    [session] = client.get("/v1/sessions", headers=auth).json()
    assert session["state"] == "needs_permission"
    answer = client.post(f"/v1/sessions/{session['id']}/approve", json={"option": "1"}, headers=auth)
    assert answer.status_code == 200 and pane.sent


def with_draft(words: str) -> str:
    text = COLOURED["idle-160x40"]
    at = re.search(r"❯(?:\x1b\[[0-9;:]*m)*\xa0", text)
    assert at is not None
    return text[: at.end()] + words + text[at.end() :]


@pytest.mark.parametrize(("words", "state"), [("", BoxState.EMPTY), ("a made-up draft", BoxState.TAKEN)])
def test_the_input_box_under_a_pane_is_read(words: str, state: BoxState) -> None:
    """The pane ends at the box's upper rule, which goes on under it."""
    screen = with_draft(words)
    assert CLAUDE.box_state((screen, None)) is state
    assert (CLAUDE.typed_text(screen) or "").strip() == words
    assert CLAUDE.composer_empty(screen) is (state is BoxState.EMPTY)
    plain = re.sub(r"\x1b\[[0-9;:]*m", "", screen)
    assert CLAUDE.classify(plain, width=160).state == AgentState.IDLE


@pytest.mark.parametrize("name", ["command-160x40", "question-160x40", "long-330x50", "plan-160x40"])
def test_a_dialog_beside_a_pane_is_no_input_box(name: str) -> None:
    assert CLAUDE.box_state((COLOURED[name], None)) is BoxState.NOT_KNOWN
    assert not CLAUDE.composer_empty(COLOURED[name])


def test_an_answer_is_checked_against_the_chat_alone() -> None:
    answers = TerminalAnswers(CLAUDE, lambda: SCREENS["question-160x40"], lambda _: None, lambda _: None)
    assert "│" not in answers.read() and "Made-up steps" not in answers.read()
    assert "Which made-up option 1?" in answers.read()


def test_a_file_that_replaces_the_shipped_one_reads_beside_a_pane_too(tmp_path: Path) -> None:
    (tmp_path / "claude-code.toml").write_text('replace = true\nname = "claude-code"\nbinary = "claude"\n')
    chat, columns = load_runtimes(tmp_path)["claude-code"].chat_of(COMMAND, 160)
    assert columns == EDGE and "│" not in chat


# --- What is no side pane ---------------------------------------------------------------------------------------------


def test_without_a_pane_a_screen_is_left_as_it_is() -> None:
    for text in [value for value in vars(dialog_captures).values() if isinstance(value, str) and "\n" in value]:
        assert CLAUDE.chat_of(text, 100) == (text, 100)


TABLE = ["│ Made-up │ Words  │"] * 12


@pytest.mark.parametrize("under", [["└─────────┴────────┘", ""], [""], ["", "● More words.", ""]])
def test_a_table_from_the_top_row_on_is_the_chat_s(under: list[str]) -> None:
    box = ["─" * 100, "❯ ", "─" * 100, "  ? for shortcuts"]
    for below in (box, dialog_captures.BASH.rstrip("\n").split("\n")):
        text = "\n".join([*TABLE, *under, *below])
        assert CLAUDE.chat_of(text, 100) == (text, 100)


def test_an_edge_with_a_row_missing_is_none() -> None:
    rows = COMMAND.split("\n")
    rows[10] = "● Words of a reply that go on past where the edge would be, and so there is no pane at all beside it."
    text = "\n".join(rows)
    assert CLAUDE.chat_of(text, 160) == (text, 160)


def test_wide_letters_left_of_the_edge_keep_it_in_its_column() -> None:
    rows = COMMAND.split("\n")
    said = "● 编造的回答很长"
    rows[10] = said + " " * (EDGE - cells(said)) + "│"
    chat, columns = CLAUDE.chat_of("\n".join(rows), 160)
    assert columns == EDGE and said in chat and "│" not in chat
