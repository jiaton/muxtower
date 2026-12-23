"""A line no rule knows, under a dialog's choices, that takes them (or the dialog) away is logged: once, its names
masked, and `scripts/hint-watch.py` lists it. Here the dialogs with no `own_words`: a question whose choices are ticked,
the first start's theme and sign-in screens."""

import logging
import subprocess
import sys
from pathlib import Path

import pytest

from muxtower.runtimes.spec import load_runtimes
from tests import dialog_captures as captures

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/hint-watch.py"
LINE = "Saved in /home/user/demo/notes.md now"
MASKED = "Saved in … now"
RULES = {
    "TICKS_PHONE": "dialog-menu",
    "THEME": "first-start-theme",
    "THEME_PHONE": "first-start-theme",
    "THEME_SHORT": "first-start-theme",
    "SIGN_IN": "first-start-login",
    "SIGN_IN_PHONE": "first-start-login",
}
UNDER = {
    "right under": f"\n   {LINE}",
    "apart": f"\n\n   {LINE}",
    "at the edge": f"\n{LINE}",
    "at the edge, apart": f"\n\n{LINE}",
    "with more under it": f"\n\n   {LINE}\n   and one more",
}


@pytest.mark.parametrize("under", UNDER)
@pytest.mark.parametrize("name", RULES)
def test_a_line_that_takes_the_choices_away_is_logged_once(
    caplog: pytest.LogCaptureFixture, name: str, under: str
) -> None:
    runtime = load_runtimes(None)["claude-code"]
    screen = vars(captures)[name].rstrip()
    assert runtime.classify(screen).options and not caplog.records
    offered = [runtime.classify(f"{screen}{UNDER[under]}\n").options for _ in range(2)][0]
    said = [r.getMessage() for r in caplog.records]
    want = f"runtime claude-code: rule {RULES[name]}: no choices, for a line under them: {MASKED}"
    assert said == ([] if offered else [want])
    assert not offered or (name, under) == ("THEME_SHORT", "right under")  # read as its footer, wrapped: kept


@pytest.mark.parametrize("name", [n for n, v in vars(captures).items() if n.isupper() and isinstance(v, str)])
def test_no_dialog_as_drawn_is_logged(caplog: pytest.LogCaptureFixture, name: str) -> None:
    runtime = load_runtimes(None)["claude-code"]
    screen = vars(captures)[name].rstrip()
    for text in (screen, screen.rpartition("\n")[0], f"{screen}\n\n● A reply under it.\n"):  # partly drawn, answered
        runtime.classify(text)
    assert [r.getMessage() for r in caplog.records] == []


@pytest.mark.parametrize("name", ["BASH", "BASH_PHONE", "WRITE", "EDIT", "MCP", "PLAN", "PLAN_PHONE"])
@pytest.mark.parametrize("first", ["\n", "\n\n"])
def test_two_lines_apart_from_each_other_are_not_silent(
    caplog: pytest.LogCaptureFixture, name: str, first: str
) -> None:
    """Both under the footer, or one above it and one below."""
    choices, _, footer = vars(captures)[name].rstrip().rpartition("\n")
    for text in (
        f"{choices}\n{footer}{first}   {LINE}\n\n   Kept in the list\n",
        f"{choices.rstrip()}{first}   {LINE}\n\n{footer}\n\n   Kept in the list\n",
    ):
        caplog.clear()
        runtime = load_runtimes(None)["claude-code"]
        assert [runtime.classify(text).options for _ in range(2)] == [[], []]
        [said] = [r.getMessage() for r in caplog.records]
        assert said.endswith((f"under them: {MASKED}", "under them: Kept in the list"))


def test_hint_watch_lists_each(tmp_path: Path) -> None:
    log = tmp_path / "daemon.log"
    handler = logging.FileHandler(log, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))  # as `muxtower serve`
    logger = logging.getLogger("muxtower.runtimes")
    logger.addHandler(handler)
    try:
        for _ in range(2):  # two runs of the daemon
            for name in ("TICKS_PHONE", "THEME", "SIGN_IN"):
                screen = vars(captures)[name].rstrip()
                load_runtimes(None)["claude-code"].classify(f"{screen}{UNDER['apart']}\n")
    finally:
        logger.removeHandler(handler)
        handler.close()
    command = [sys.executable, str(SCRIPT), str(log)]
    ran = subprocess.run(command, capture_output=True, text=True, check=True)  # noqa: S603
    listed = [row.partition(" .. ")[2].split("  ", 1)[1] for row in ran.stdout.splitlines()]
    assert all(row.startswith("2x  ") for row in ran.stdout.splitlines())
    assert listed == [
        f"runtime claude-code: rule {RULES[name]}: no choices, for a line under them: {MASKED}"
        for name in ("TICKS_PHONE", "THEME", "SIGN_IN")
    ]
