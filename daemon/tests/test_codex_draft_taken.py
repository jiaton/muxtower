"""A Codex draft that quotes a dialog, in full view: where the dialog rules find a draft, the input box holds one. No
words go into it, with an Enter or without."""

import pytest
from fastapi import FastAPI

from muxtower.errors import BoxTaken
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.patterns import ScreenPattern
from muxtower.runtimes.spec import BoxState, load_runtimes
from muxtower.terminal.models import SendInput
from muxtower.terminal.service import Sender
from tests import codex_captures, screens
from tests.fakes import FakeTmux
from tests.test_codex_quoted_approval import Auto

CODEX = load_runtimes(None)["codex"]
RULE = "─" * 100
STATUS = "  a-model default · ~/demo"
DIALOGS = {
    f"{module.__name__}.{k}": v
    for module in (screens, codex_captures)
    for k, v in vars(module).items()
    if k.isupper()
    and isinstance(v, str)
    and (module is codex_captures or k.startswith("CODEX"))
    and k != "CODEX_QUOTED_CHOICES"
    and CODEX.classify(v).state in APPROVABLE_STATES
}


def own(dialog: str) -> list[str]:
    """The dialog's lines, without the conversation above it."""
    lines = dialog.strip("\n").split("\n")
    said = [at for at, line in enumerate(lines) if line[:1] in ("›", "•", "■") and not line[1:].lstrip()[:1].isdigit()]
    return "\n".join(lines[said[-1] + 1 :] if said else lines).strip("\n").split("\n")


def quoted(dialog: str) -> str:
    """What is typed: the draft's first line, then the dialog, indented."""
    return "› look at this\n" + "\n".join(f"  {line}" if line.strip() else "" for line in own(dialog))


DRAFTS = {
    **{name: getattr(codex_captures, name) for name in ("DRAFT_100X45", "DRAFT_100X13", "DRAFT_45X13")},
    **{f"{name}, ruled": f"• Done.\n\n{RULE}\n{quoted(v)}\n{RULE}\n{STATUS}" for name, v in DIALOGS.items()},
    **{f"{name}, older": f"• Done.\n\n{quoted(v)}\n\n{STATUS}" for name, v in DIALOGS.items()},
}


@pytest.mark.parametrize("name", DRAFTS)
def test_a_box_whose_draft_quotes_a_dialog_is_taken(name: str) -> None:
    assert CODEX.classify(DRAFTS[name]).options == []
    assert CODEX.box_state((DRAFTS[name], None)) is BoxState.TAKEN
    assert not CODEX.composer_empty(DRAFTS[name])


@pytest.mark.parametrize("enter", [True, False])
@pytest.mark.parametrize("name", ["DRAFT_100X45", "DRAFT_100X13", "DRAFT_45X13"])
def test_nobodys_words_go_into_it(app: FastAPI, tmux: FakeTmux, name: str, enter: bool) -> None:
    auto = Auto(app, tmux)
    auto.pane.screen = DRAFTS[name]
    for sender in Sender:
        for unseen_ok in (True, False):
            with pytest.raises(BoxTaken):
                app.state.terminal.send(auto.sid, SendInput(text="hello", enter=enter, box_unseen_ok=unseen_ok), sender)
    assert auto.pane.sent == []


@pytest.mark.parametrize("where", ["bottom", "composer", "typed", "item", "dialog_end", "prompt"])
def test_a_pattern_out_of_time_never_says_it_is_empty(where: str) -> None:
    runtime = load_runtimes(None)["codex"]
    slow = ScreenPattern("made up", "x", 0)
    slow._rests_until = float("inf")
    setattr(runtime if where == "prompt" else runtime.layout, where, slow)
    said = runtime.box_state((DRAFTS["DRAFT_100X45"], None))
    assert said is BoxState.NOT_KNOWN


def test_in_shell_mode_it_says_so() -> None:
    screen = DRAFTS["DRAFT_100X45"].replace("› Would", "! Would")
    assert CODEX.box_state((screen, None)) is BoxState.SHELL


ABOVE = {
    "alone": "",
    "a reply": "• Done.\n\n",
    "a message and a reply": "› look at this\n\n• It asks:\n\n",
    # The owner's, with nothing said by the agent between: only the dialog's own shape tells it from a draft.
    "a message": "› look at this\n\n",
    "a message of two lines": "› look at this\n  and tell me what it says\n\n",
}
# Read as idle right under a message, by the dialog rules themselves, so the box is taken by them: a sign-in, which is
# up before there is any message, and a question taller than its pane, which leaves no room for one.
READ_AS_A_DRAFT = ("tests.screens.CODEX_FIRST_SIGN_IN", "tests.codex_captures.LONG_QUESTION_45X13")


@pytest.mark.parametrize("above", ABOVE)
@pytest.mark.parametrize("name", DIALOGS)
def test_a_real_dialog_is_no_draft(name: str, above: str) -> None:
    lost = name in READ_AS_A_DRAFT and above.startswith("a message") and "reply" not in above
    for dialog in (DIALOGS[name], "\n".join(own(DIALOGS[name]))):
        screen = ABOVE[above] + dialog
        assert CODEX.box_state((screen, None)) is (BoxState.TAKEN if lost else BoxState.NOT_KNOWN)
        assert not lost or CODEX.classify(screen).state == AgentState.IDLE


@pytest.mark.parametrize("name", ["DRAFT_100X45", "DRAFT_45X13"])
def test_nor_is_what_the_agent_quotes_under_a_message_with_no_box_to_see(name: str) -> None:
    text = "\n".join(line for line in DRAFTS[name].split("\n") if "─" not in line).replace("› Would", "  Would", 1)
    text = text.replace("› $", "  $", 1)
    assert CODEX.box_state((f"› look at this\n\n• It asks:\n{text}", None)) is BoxState.NOT_KNOWN
