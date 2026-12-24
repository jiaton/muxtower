"""Claude Code's sign-in screens with a line muxtower does not know (a new version's, or another footer): still the
sign-in, never a dialog like any other or an idle session. What only quotes one is none. Made-up lines."""

import textwrap

import pytest
from fastapi import FastAPI

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Classification, load_runtimes
from tests import dialog_captures, screens
from tests.fakes import FakeTmux
from tests.test_send_held import Held

CLAUDE = load_runtimes(None)["claude-code"]
CHOOSE = {
    "first": (screens.FIRST_LOGIN, 100),
    "panel": (screens.LOGIN_SELECT, 100),
    "sign_in": (dialog_captures.SIGN_IN, 100),
    "phone": (dialog_captures.SIGN_IN_PHONE, 45),
}
CODE = {"panel": (screens.LOGIN_CODE, 100), "first": (screens.ONBOARD_CODE, 99)}
ALL = {**{f"choose {k}": v for k, v in CHOOSE.items()}, **{f"code {k}": v for k, v in CODE.items()}}
NEW = "Need help? See the made-up guide"
CUE = ("Select login method:", "Paste code here if prompted")


def _lines(screen: str) -> tuple[list[str], int]:
    lines = screen.rstrip().split("\n")
    return lines, next(i for i, line in enumerate(lines) if line.strip() in CUE)


def with_a_new_line(screen: str) -> dict[str, str]:
    lines, cue = _lines(screen)
    found = {
        "last": [*lines, "", f" {NEW}"],
        "right under the last": [*lines, f" {NEW}"],
        "last, not indented": [*lines, "", NEW],
        "under the cue": [*lines[: cue + 1], "", f" {NEW}", *lines[cue + 1 :]],
    }
    if (second := next((i for i, line in enumerate(lines) if line.strip().startswith("2.")), None)) is not None:
        found["between choices"] = [*lines[:second], f" {NEW}", *lines[second:]]
        found["between choices, apart"] = [*lines[:second], "", f" {NEW}", "", *lines[second:]]
    if lines[-1].strip().startswith("Esc to"):
        found["above the footer"] = [*lines[:-1], f" {NEW}", "", lines[-1]]
        found["another footer"] = [*lines[:-1], " Enter to confirm · q to quit"]
    return {where: "\n".join(said) + "\n" for where, said in found.items()}


CASES = [
    pytest.param(name, screen, width, id=f"{name}, {where}")
    for name, (known, width) in ALL.items()
    for where, screen in with_a_new_line(known).items()
]


def read(screen: str, width: int | None) -> Classification:
    return CLAUDE.classify(screen, width=width)


@pytest.mark.parametrize(("name", "screen", "width"), CASES)
@pytest.mark.parametrize("sized", [True, False])
def test_it_is_still_the_sign_in(name: str, screen: str, width: int, sized: bool) -> None:
    found = read(screen, width if sized else None)
    assert (found.state, found.login, found.detail) == (AgentState.NEEDS_ANSWER, True, None)
    assert found.rule == ("first-start-login" if name.startswith("choose") else found.rule)
    # Typed into only where it is certain: at a first start it can be a reply that quotes one.
    assert found.takes_text == (name == "code panel")


@pytest.mark.parametrize("name", CHOOSE)
def test_no_choice_is_offered_with_a_line_not_known_among_or_under_them(name: str) -> None:
    screen, width = CHOOSE[name]
    offered = {where: [o.key for o in read(said, width).options] for where, said in with_a_new_line(screen).items()}
    shown = {"under the cue", "another footer"}
    assert offered == {where: ["1", "2", "3"] if where in shown else [] for where in offered}


@pytest.mark.parametrize("name", ALL)
def test_what_only_quotes_it_is_no_sign_in(name: str) -> None:
    screen, width = ALL[name]
    lines, cue = _lines(textwrap.indent(screen, "  "))
    whole, from_cue = "\n".join(lines), "\n".join(lines[cue:])
    rule = "─" * width
    asks = "\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n\n Esc to cancel · Tab to amend\n"
    quotes = {
        "in a reply": f"● It shows:\n\n{whole}\n\n  and more.\n",
        "right under its first line": f"● It shows:\n{from_cue}\n\n  and more.\n",
        "above the input box": f"● It shows:\n\n{whole}\n\n  and more.\n\n{rule}\n❯ \n{rule}\n",
        "scrolled up": f"{screen}\n● Signed in.\n",
        "in a permission": f"● Bash(x)\n\n{rule}\n Bash command\n\n{whole}\n   run it\n{asks}",
        "in one cut off above": f"{from_cue}\n   run it\n{asks}",
        "its cue alone": f"{lines[cue]}\n   run it\n{asks}",
    }
    assert [where for where, said in quotes.items() if read(said, width).login] == []


@pytest.mark.parametrize("quoted", [screens.FIRST_LOGIN, screens.ONBOARD_CODE])
def test_a_reply_misread_as_one_costs_no_message(app: FastAPI, tmux: FakeTmux, quoted: str) -> None:
    """Its start scrolled off and no input box on the screen, a reply looks as a first start does. What the owner sends
    then is typed nowhere, and is theirs to send once the box is back."""
    reply = f"  some of a reply\n\n{textwrap.indent(quoted, '  ')}\n  and more.\n"
    s = Held(app, tmux)
    s.shows(reply)
    assert read(reply, 100).login
    s.hold("and then Y")
    s.shows(reply)
    assert [h["text"] for h in s.held()] == [None, None] and s.pane.sent == []
    s.shows(screens.IDLE_BOX)
    s.shows(screens.IDLE_BOX)
    assert [(h["text"], h["delivery"]) for h in s.held()] == [("also do X", "owner"), ("and then Y", "owner")]
    assert s.pane.sent == [] and s.send(1)[0] == 204
    assert s.pane.sent == [("text", "and then Y"), ("key", "Enter")]
    assert [h["text"] for h in s.held()] == ["also do X"]
