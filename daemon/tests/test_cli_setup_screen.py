"""What `muxtower setup` draws (`cli/setup/screen.py`): a mark with its word, the default told apart, plain text where
nobody reads colour, and Rich loaded by setup alone. Asserted on words; escape codes only as there or not."""

import io
import subprocess
import sys
from pathlib import Path

import pytest

from muxtower.cli.setup import service
from muxtower.cli.setup.screen import RichScreen
from muxtower.cli.setup.steps import Mark, Option, run_step
from muxtower.cli.setup.system import Ran
from tests.setup_fakes import Machine


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture(autouse=True)
def no_colour_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("NO_COLOR", "FORCE_COLOR", "COLUMNS", "TTY_COMPATIBLE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")


def drawn(file: io.StringIO, terminal: bool = True) -> str:
    screen = RichScreen(file, terminal)
    screen.header("Step 2 of 4 · Background service")
    for mark in Mark:
        screen.status(mark, "how it stands")
    screen.choices("Which?", [Option("a", "Not now", "as before"), Option("b", "Install it")])
    return file.getvalue()


def test_a_terminal_gets_colour_and_each_mark_its_word() -> None:
    text = drawn(Terminal())
    assert "\x1b[32m" in text and "✓ ok" in text and "! warning" in text and "✗ problem" in text


def test_no_color_draws_no_colour(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    text = drawn(Terminal())
    assert "\x1b[3" not in text and "✓ ok" in text


@pytest.mark.parametrize("forced", [False, True])
def test_a_pipe_and_a_report_get_plain_text(monkeypatch: pytest.MonkeyPatch, forced: bool) -> None:
    if forced:
        monkeypatch.setenv("FORCE_COLOR", "1")
    text = drawn(io.StringIO(), terminal=False)
    assert "\x1b" not in text and "Step 2 of 4 · Background service" in text
    assert "  › 1  Not now     (default: Enter)" in text and "    2  Install it\n" in text


def test_an_ascii_terminal_gets_words_it_can_show() -> None:
    raw = io.BytesIO()
    file = io.TextIOWrapper(raw, encoding="ascii")
    screen = RichScreen(file, terminal=False)
    screen.header("Step 1 of 4 · Checks")
    for mark in Mark:
        screen.status(mark, "Ada's café…")
    screen.choices("Which?", [Option("a", "Later"), Option("b", "Now")])
    file.flush()
    text = raw.getvalue().decode("ascii")
    assert "Step 1 of 4 - Checks" in text and "x problem" in text and "> 1  Later" in text and "caf?..." in text


def test_a_name_with_brackets_and_escapes_is_shown_as_it_is() -> None:
    file = io.StringIO()
    screen = RichScreen(file, terminal=False)
    screen.status(Mark.OK, "Paired: [red]Ada[/red] :smile:\x1b[2J")
    screen.line("[bold]x")
    assert "Paired: [red]Ada[/red] :smile:[2J\n" in file.getvalue() and "[bold]x\n" in file.getvalue()


@pytest.mark.parametrize("terminal", [True, False])
def test_a_command_is_never_broken_over_lines(terminal: bool) -> None:
    command = "launchctl bootstrap gui/501 /Users/ada/Library/LaunchAgents/" + "a-long-name/" * 12 + "x.plist"
    file = Terminal() if terminal else io.StringIO()
    screen = RichScreen(file, terminal)
    screen.note(f"To switch now: `{command}`")
    screen.status(Mark.OK, command)
    assert file.getvalue().count(command) == 2


def test_path_folders_left_out_take_one_line_and_all_of_them_with_verbose(tmp_path: Path) -> None:
    said = []
    for verbose in (False, True):
        machine = Machine(tmp_path / str(verbose), "darwin", ["2"])
        gone = [f"/opt/old-tool-{n}/bin" for n in range(12)]
        machine.env["PATH"] = ":".join([*gone, gone[0], str(tmp_path)])
        machine.system.answers = {"launchctl print": Ran(113)}
        machine.system.effects["launchctl bootstrap"] = lambda m=machine: setattr(m.daemon, "up", True)  # type: ignore[misc]
        run_step(machine.context(verbose=verbose), service.SERVICE)
        said.append(machine.text())
        assert "PATH: 12 folders that don't exist were left out" in said[-1]
    assert "/opt/old-tool-3/bin" not in said[0] and "Wrote" not in said[0]
    assert all(folder in said[1] for folder in gone) and "Wrote" in said[1]


@pytest.mark.parametrize("module", ["muxtower.cli.main", "muxtower.cli.serve", "muxtower.cli.setup"])
def test_only_drawing_setup_loads_the_screen(module: str) -> None:
    """Not "is Rich loaded": httpx imports it for its own command line wherever it is installed."""
    src = str(Path(__file__).parents[1] / "src")
    code = (
        f"import sys; sys.path.insert(0, {src!r}); import {module}; print('muxtower.cli.setup.screen' in sys.modules)"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)  # noqa: S603
    assert done.stdout == "False\n"
