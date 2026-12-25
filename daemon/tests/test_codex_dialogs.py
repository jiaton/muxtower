"""Codex's dialogs as it draws them (`codex_captures`): each is known at every size, under the owner's message too, and
a message sent then waits instead of answering it."""

import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from tests import codex_captures as captures
from tests import screens
from tests.fakes import FakeTmux
from tests.test_codex_quoted_approval import Auto
from tests.test_held_persisted import _client
from tests.test_task_box import team
from tests.test_teams import _tool

CODEX = load_runtimes(None)["codex"]
READS = {
    "COMMAND": (AgentState.NEEDS_PERMISSION, "command-approval"),
    "LONG_COMMAND": (AgentState.NEEDS_PERMISSION, "command-approval"),
    "EDIT": (AgentState.NEEDS_PERMISSION, "edit-approval"),
    "MCP": (AgentState.NEEDS_PERMISSION, "mcp-approval"),
    "QUESTION": (AgentState.NEEDS_ANSWER, "question"),
    "PLAN": (AgentState.PLAN_REVIEW, "plan-review"),
    "TRUST": (AgentState.NEEDS_TRUST, "workspace-trust"),
    "LONG_QUESTION": (AgentState.NEEDS_ANSWER, "question"),
    "NOTES": (AgentState.NEEDS_ANSWER, "question"),
    "TWO": (AgentState.NEEDS_ANSWER, "question"),
    "LAST": (AgentState.NEEDS_ANSWER, "question"),
    "LAST_NOTES": (AgentState.NEEDS_ANSWER, "question"),
    "UPGRADE": (AgentState.NEEDS_ANSWER, "dialog-unknown"),
}
# Taller than its pane: neither its title nor its footer is left, and one choice of three.
CUT = "LONG_QUESTION_45X13"
ONE_OF_THREE = (CUT, "LONG_QUESTION_100X13")
DIALOGS = {name: text for name, text in vars(captures).items() if name.rpartition("_")[0] in READS}
IDLE = "› \x1b[2mAsk Codex to do anything\x1b[0m\n\n  gpt-5.5 default · ~/projects/web\n"
SAID = "› Do the made-up thing\n  and tell me when it is done\n\n"
APPROVED = [name for name in DIALOGS if READS[name.rpartition("_")[0]][0] == AgentState.NEEDS_PERMISSION]


def under(above: str, name: str) -> str:
    """The dialog under more conversation. One that fills its pane has none above it, and a tool's approval always has
    the call it is about."""
    if name == CUT or not above:
        return DIALOGS[name]
    call = "• Calling\n  └ madeup.note({})\n\n" if name.startswith("MCP") and "Calling" not in DIALOGS[name] else ""
    return above + call + DIALOGS[name]


def width(name: str) -> int:
    return int(name.rpartition("_")[2].partition("X")[0])


@pytest.mark.parametrize("above", ["", SAID, "• Said something\n\n", "• Said something\n\n" + SAID])
@pytest.mark.parametrize("name", DIALOGS)
def test_a_dialog_is_known_at_every_size(name: str, above: str) -> None:
    found = CODEX.classify(under(above, name), width=width(name))
    state, rule = READS[name.rpartition("_")[0]]
    assert (found.state, found.rule) == (state, "dialog-unknown" if name == CUT else rule)
    # One choice of three is no list to pick from: answered in the terminal.
    assert len(found.options) >= (0 if name in ONE_OF_THREE else 2)


@pytest.mark.parametrize("above", ["", SAID], ids=["", "message"])
@pytest.mark.parametrize("name", DIALOGS)
def test_a_message_sent_at_a_dialog_is_not_typed(app: FastAPI, tmux: FakeTmux, name: str, above: str) -> None:
    client, auth = _client(app)
    pane = tmux.add_pane("default", "work", "codex")
    pane.screen, pane.width = under(above, name), width(name)
    app.state.monitor.tick()
    [session] = client.get("/v1/sessions", headers=auth).json()
    url = f"/v1/sessions/{session['id']}"
    assert client.post(f"{url}/input", headers=auth, json={"text": "Hi", "enter": True}).status_code == 202
    for _ in range(3):
        app.state.monitor.tick()
        app.state.directory.deliver_held()
    assert pane.sent == []
    [held] = client.get(url, headers=auth).json()["held_inputs"]
    pane.screen = pane.ansi = IDLE
    for _ in range(3):
        app.state.monitor.tick()
        app.state.directory.deliver_held()
    if name in APPROVED:  # goes in by itself, as after a permission of Claude Code's
        assert pane.sent == [("text", "Hi"), ("key", "Enter")]
    else:  # after a question, a plan or trust it stays the owner's
        assert pane.sent == [] and held["delivery"] == "owner"


@pytest.mark.parametrize("name", DIALOGS)
def test_a_teammates_task_waits_through_a_dialog(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    token, _, _ = team(app, client, tmux, tmp_path)
    pane = tmux.add_pane("default", "work", "codex")
    pane.screen, pane.width = under(SAID, name), width(name)
    app.state.monitor.tick()
    [worker] = [s for s in app.state.directory.list() if s.runtime == "codex"]
    _tool(client, token, "send_task", to=worker.id, text="Made-up work")
    for _ in range(3):
        app.state.monitor.tick()
        app.state.team_tasks.deliver()
    assert pane.sent == []
    pane.screen = pane.ansi = IDLE
    for _ in range(3):
        app.state.monitor.tick()
        app.state.team_tasks.deliver()
    assert [text.split("] ", 1)[1] for kind, text in pane.sent if kind != "key"] == ["Made-up work"]


@pytest.mark.parametrize("above", ["", SAID], ids=["", "message"])
@pytest.mark.parametrize("name", DIALOGS)
def test_auto_approve_answers_the_permissions_alone(app: FastAPI, tmux: FakeTmux, name: str, above: str) -> None:
    auto = Auto(app, tmux)
    auto.pane.width = width(name)
    assert auto.look(under(above, name)) == ([("key", "Enter")] if name in APPROVED else [])


@pytest.mark.parametrize(
    ("was", "now"),
    [
        ("Run the tool and continue", "Run it"),
        ("enter to submit | esc to cancel", "enter to go"),
        ("1. Allow ", "1. Sure "),
    ],
    ids=["choice", "footer", "label"],
)
def test_a_tool_approval_worded_otherwise_is_the_owners(app: FastAPI, tmux: FakeTmux, was: str, now: str) -> None:
    screen = captures.MCP_100X45.replace(was, now)
    assert screen != captures.MCP_100X45 and Auto(app, tmux).look(screen) == []
    assert CODEX.classify(screen).state == AgentState.NEEDS_ANSWER


@pytest.mark.parametrize("name", DIALOGS)
def test_a_draft_that_quotes_a_dialog_is_still_a_draft(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    quoted = "".join(f"  {line}".rstrip() + "\n" for line in DIALOGS[name].splitlines())
    auto = Auto(app, tmux)
    for end in ("\n  default\n", "\n  made-up-model default · ~/demo\n  ? for shortcuts\n"):
        draft = "› What does this ask?\n" + quoted + end
        assert CODEX.classify(draft, width=width(name)).state == AgentState.IDLE
        assert auto.look(draft) == []


def quotes() -> dict[str, str]:
    """A reply that quotes a whole dialog, and a plan that does, before the box or the plan's own question is drawn."""
    found = {}
    for name, text in vars(captures).items():
        if name.startswith("REPLY_"):
            reply = text[: text.index("─" * 8)].rstrip()  # the box is not drawn yet
            quote = reply[: reply.index("  Worked for")].rstrip()
            found |= {f"{name} whole": quote, f"{name} worked": reply}
            found[f"{name} more"] = f"{quote}\n\n  Say yes to that one."
            if "• " in quote:
                plan = quote.replace("• Codex asks like this:", "• Proposed Plan\n\n  # A made-up plan\n\n  It asks:")
                found |= {f"{name} plan": plan, f"{name} plan, more": f"{plan}\n\n  • Step two"}
    return found


QUOTES = quotes()


@pytest.mark.parametrize("quote", QUOTES)
def test_a_whole_dialog_quoted_with_no_box_on_screen_is_not_approved(app: FastAPI, tmux: FakeTmux, quote: str) -> None:
    assert Auto(app, tmux).look(QUOTES[quote]) == []
    assert CODEX.classify(QUOTES[quote]).state != AgentState.NEEDS_PERMISSION


@pytest.mark.parametrize("name", [name for name in vars(captures) if name.startswith(("REPLY_", "DRAFT_"))])
def test_with_the_box_on_screen_what_quotes_a_dialog_is_idle(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    screen = vars(captures)[name]
    assert CODEX.classify(screen, width=width(name)).state == AgentState.IDLE
    assert Auto(app, tmux).look(screen) == []


@pytest.mark.parametrize("picked", [2, 3])
@pytest.mark.parametrize("name", ["COMMAND_100X45", "COMMAND_45X45", "EDIT_100X13", "MCP_100X45", "MCP_45X13"])
def test_a_permission_is_one_wherever_its_cursor_is(name: str, picked: int) -> None:
    if name.startswith("MCP"):
        moved = DIALOGS[name].replace("  › 1.", "    1.").replace("    2.", "  › 2.")
    else:
        moved = DIALOGS[name].replace("› 1.", "  1.").replace(f"  {picked}.", f"› {picked}.")
    assert moved != DIALOGS[name]
    assert CODEX.classify(moved, width=width(name)).rule == READS[name.rpartition("_")[0]][1]


@pytest.mark.parametrize(
    ("name", "cut"),
    [(name, "title") for name in DIALOGS if not name.startswith("LONG_QUESTION")]
    + [(name, "title and footer") for name in DIALOGS if name.startswith(("QUESTION", "MCP"))],
)
def test_a_dialog_with_a_part_off_screen_is_never_idle(app: FastAPI, tmux: FakeTmux, name: str, cut: str) -> None:
    """In a short pane Codex shortens a permission, a plan or trust and keeps their footer; a question can lose it."""
    lines = DIALOGS[name].rstrip().split("\n")
    rows = [i for i, line in enumerate(lines) if line.lstrip(" ›")[:3] in ("1. ", "2. ", "3. ")]
    lines = lines[max(rows[0] - 1, 0) :] if cut == "title" else lines[max(rows[0] - 1, 0) : rows[-1] + 1]
    screen = "\n".join(lines)
    found = CODEX.classify(screen, width=width(name))
    assert found.state in (AgentState.NEEDS_ANSWER, AgentState.PLAN_REVIEW, AgentState.NEEDS_TRUST), found.state
    assert Auto(app, tmux).look(screen) == []


EDGE_DIALOGS = [name for name in DIALOGS if name.startswith(("COMMAND", "LONG_COMMAND", "EDIT", "PLAN", "TRUST"))]


@pytest.mark.parametrize("above", ["", SAID, "• Said something\n\n" + SAID], ids=["", "message", "reply and message"])
@pytest.mark.parametrize("name", [*EDGE_DIALOGS, *(name for name in DIALOGS if name.startswith("MCP"))])
def test_a_known_title_over_choices_that_end_the_screen_is_a_dialog(
    app: FastAPI, tmux: FakeTmux, name: str, above: str
) -> None:
    """Its footer is not drawn (yet): the list is the last thing there, its title above."""
    lines = under(above, name).rstrip().split("\n")
    last = max(i for i, line in enumerate(lines) if line.lstrip(" ›")[:3] in ("1. ", "2. ", "3. "))
    while last + 1 < len(lines) and lines[last + 1].startswith("     "):
        last += 1
    screen = "\n".join(lines[: last + 1])
    assert CODEX.classify(screen, width=width(name)).state not in (AgentState.IDLE, AgentState.UNKNOWN)
    assert Auto(app, tmux).look(screen) == []


@pytest.mark.parametrize("name", [name for name in DIALOGS if name != CUT])
def test_what_is_left_of_a_list_over_its_footer_is_never_idle(app: FastAPI, tmux: FakeTmux, name: str) -> None:
    """The pane is shorter than the list: the row with the cursor is off its top."""
    lines = DIALOGS[name].rstrip().split("\n")
    at = max(i for i, line in enumerate(lines) if line.lstrip().startswith("›") and line.lstrip("› ")[:1].isdigit())
    if name in ONE_OF_THREE or not lines[-1].strip():
        return
    for top in range(at + 1, len(lines)):
        screen = "\n".join(lines[top:])
        if not any(line.lstrip()[:1].isdigit() and ". " in line for line in lines[top:]):
            break
        assert CODEX.classify(screen, width=width(name)).state == AgentState.NEEDS_ANSWER, screen


@pytest.mark.parametrize("top", [3, 4])
def test_the_first_sign_in_with_its_title_off_the_screen_is_the_owner_s(top: int) -> None:
    found = CODEX.classify("\n".join(screens.CODEX_FIRST_SIGN_IN.split("\n")[top:]))
    assert found.state == AgentState.NEEDS_ANSWER


def test_the_first_sign_in_is_known_however_long_it_is() -> None:
    longer = screens.CODEX_FIRST_SIGN_IN.replace(
        "  4. Use Amazon",
        "".join(f"  {n}. A made-up way\n     to sign in\n\n" for n in range(4, 24)) + "  24. Use Amazon",
    )
    assert longer.count("\n") > 60
    assert CODEX.classify(longer).rule == "first-start-sign-in"


def test_a_command_is_said_however_long_the_reason_above_it() -> None:
    reason = "".join(f"  made-up line {n} of the reason\n" for n in range(20))
    longer = DIALOGS["COMMAND_100X45"].replace("  $ touch", f"{reason}\n  $ touch")
    found = CODEX.classify(longer, width=100)
    assert (found.rule, found.detail) == ("command-approval", "$ touch made-up.txt")
    assert "$" not in (CODEX.classify(longer.replace("  $ touch made-up.txt", ""), width=100).detail or "")


TITLES = (
    "Would you like to run the following command?",
    "Would you like to make the following edits?",
    "Would you like to send input to the existing terminal?",
    "Do you want to approve network access",
    "Approve app tool call?",
    "Question 1/1 (1 unanswered)",
    "Implement this plan?",
    "Approaching rate limits",
    "Trust this folder?",
    "Do you trust the contents of this directory?",
    "Hooks need review",
)
KNOWN = [n for n in DIALOGS if n not in ("MCP_45X13", CUT) and not n.startswith("UPGRADE")]


@pytest.mark.parametrize("title", TITLES)
@pytest.mark.parametrize("name", KNOWN)
def test_a_title_in_the_talk_above_names_no_other_dialog(name: str, title: str) -> None:
    alone = CODEX.classify(DIALOGS[name], width=width(name))
    for talk in (f"• It says:\n\n  {title}\n\n  and waits.\n\n", f"› What is it?\n\n• {title}\n\n"):
        found = CODEX.classify(talk + CALL + DIALOGS[name], width=width(name))
        assert (found.state, found.rule, found.detail) == (alone.state, alone.rule, alone.detail)


@pytest.mark.parametrize("said", ["› 1. Do this\n  2. Then that", "› 1. Enter the made-up name\n  2. Escape it"])
@pytest.mark.parametrize(
    "end", ["", "\n\n  gpt-5.5 default · ~/projects/web", "\n" + "─" * 40 + "\n  default · ~/demo"]
)
def test_a_numbered_message_of_the_owner_s_is_no_dialog(said: str, end: str) -> None:
    assert CODEX.classify(said + end).state != AgentState.NEEDS_ANSWER


STATUS = "  gpt-5.5 default · ~/projects/web"
DRAFTS = {
    "enter": "› 1. Open it\n  enter the made-up name\n  2. Save",
    "esc": "› 1. Open it\n  esc closes it\n  2. Save",
    "press enter": "› 1. Open it\n  press enter twice\n  2. Save",
    "last": "› 1. Open it\n  2. Save\n  enter the made-up name",
    "a footer's words, then more": "› 1. Open it\n  press enter to confirm\n  2. Save",
}


@pytest.mark.parametrize("above", ["", SAID, "• Said something\n\n"], ids=["", "message", "reply"])
@pytest.mark.parametrize("end", ["", f"\n{STATUS}", f"\n\n{STATUS}", "\n" + "─" * 40 + "\n  default · ~/demo"])
@pytest.mark.parametrize("draft", DRAFTS)
def test_a_numbered_message_that_names_a_key_is_no_dialog(draft: str, end: str, above: str) -> None:
    found = CODEX.classify(above + DRAFTS[draft] + end)
    assert (found.state, found.options) == (AgentState.IDLE, [])


UNSEEN = [
    "enter choose · esc back",
    "enter confirm · esc cancel",
    "enter confirm | esc cancel",
    "press enter to select or esc to cancel",
    "press enter to choose",
    "enter open · tab next page · esc back",
    "↑/↓ to move · space to pick · enter to save",
    "enter/esc close · ctrl+x see more",
    "Press enter to confirm or esc to go back to options",
    "Press enter to confirm, esc to cancel",
    "enter to confirm, esc to cancel",
    "Press enter to select, or esc to cancel",
    "enter next · shift+tab previous · esc close",
    "enter open · ctrl + p preview · esc close",
    "enter pick · q quit",
    "press enter or\n  space to pick · q quit",
    "enter pick · ? help · esc back",
    "enter pick · backspace remove · esc back",
    "enter pick · 1/3",
    "1/3 · enter pick",
    "enter pick • esc back",
    "enter select · esc back\n  ^c quit",
    "enter choose · esc\n  back",
    "↑/↓ move · enter pick ·\n  esc back",
]


EDGE = "› 1. First way\n  2. Second way"
INDENTED = "  › 1. First way\n    2. Second way"


@pytest.mark.parametrize(
    ("cursor", "above"),
    [(EDGE, ""), (EDGE, SAID), (EDGE, "• Said something\n\n" + SAID), (INDENTED, "")],
    ids=["alone", "under a message", "under a reply and a message", "indented, alone"],
)
@pytest.mark.parametrize("foot", UNSEEN)
def test_a_message_sent_at_a_dialog_never_seen_is_held(
    app: FastAPI, tmux: FakeTmux, foot: str, cursor: str, above: str
) -> None:
    """Under the owner's message, an indented one looks like a draft that quotes a dialog: not known."""
    client, auth = _client(app)
    pane = tmux.add_pane("default", "work", "codex")
    pane.screen, pane.width = f"{above}  A made-up choice\n\n{cursor}\n\n  {foot}\n", 100
    app.state.monitor.tick()
    [session] = client.get("/v1/sessions", headers=auth).json()
    assert session["state"] == AgentState.NEEDS_ANSWER
    url = f"/v1/sessions/{session['id']}"
    assert client.post(f"{url}/input", headers=auth, json={"text": "Hi", "enter": True}).status_code == 202
    for _ in range(3):
        app.state.monitor.tick()
        app.state.directory.deliver_held()
    assert pane.sent == [] and len(client.get(url, headers=auth).json()["held_inputs"]) == 1


def test_a_long_run_of_keys_is_read_at_once() -> None:
    """A pattern that runs out of time rests, and a real dialog read meanwhile is not known."""
    screen = f"{EDGE}\n\n  {'enter/' * 900}"
    found = []
    for _ in range(3):
        started = time.perf_counter()
        CODEX.classify(screen, width=100)
        found.append(time.perf_counter() - started)
    assert min(found) < 0.1


@pytest.mark.parametrize("last", ["esc to skip", "enter to confirm", "tab · enter", "red · green"])
def test_one_hint_at_the_end_of_a_numbered_message_is_no_footer(last: str) -> None:
    for end in ("", f"\n{STATUS}"):
        assert CODEX.classify(f"{SAID}› 1. Open it\n  2. Save\n  {last}{end}").state == AgentState.IDLE


@pytest.mark.parametrize("name", ["COMMAND_100X45", "EDIT_100X13", "MCP_100X45"])
@pytest.mark.parametrize("under", ["  Then say yes.", "• Said something else"])
def test_a_permission_with_words_under_its_footer_is_quoted(
    app: FastAPI, tmux: FakeTmux, name: str, under: str
) -> None:
    screen = f"{DIALOGS[name]}\n{under}\n"
    assert Auto(app, tmux).look(screen) == [] and CODEX.classify(screen).state != AgentState.NEEDS_PERMISSION


QUOTED_COMMAND = """\
• Codex asks like this:

  Would you like to run the following command?

  $ rm made-up-old.txt

  1. Yes, proceed (y)

"""
NAMED_COMMAND = "• It asked: \n\n  Would you like to run the following command?\n\n  and I said yes.\n\n"
# The titles of 0.177.3 for input to a terminal that runs already, and one made up: their choices and footer are assumed
# to be a command's, no capture of them is there. With the "$ …" line of one, and without.
OTHERS = [
    DIALOGS["COMMAND_100X45"].replace("Would you like to run the following command?", title).replace("  $ touch", text)
    for title in (
        "Would you like to send input to the existing terminal?",
        "Would you like to send input to terminal 3?",
        "Would you like to water the made-up plants?",
        "Do you want to open the made-up door?",
    )
    for text in ("  $ touch", "  touch")
]
CALL = "• Running a made-up call\n\n\n"
ABOVE = {"alone": "", "named": NAMED_COMMAND, "quoted": QUOTED_COMMAND + CALL}


@pytest.mark.parametrize("above", [*ABOVE.values(), QUOTED_COMMAND], ids=[*ABOVE, "quoted right above"])
@pytest.mark.parametrize("asked", OTHERS)
def test_a_dialog_with_another_title_is_the_owner_s(app: FastAPI, tmux: FakeTmux, asked: str, above: str) -> None:
    """Whatever stands above it: a command's title there is not its own."""
    asked = asked[asked.index("• Running") :]
    for screen in (above + asked, above + asked[asked.index("\n  ") :].lstrip("\n")):
        found = CODEX.classify(screen, width=100)
        assert "following command" not in asked and found.state == AgentState.NEEDS_ANSWER
        assert found.menu is None or CODEX.choose_option(found.state, found.menu.options) is None
        assert "$ rm" not in (found.detail or "")


@pytest.mark.parametrize("above", [*ABOVE.values(), QUOTED_COMMAND], ids=[*ABOVE, "quoted right above"])
@pytest.mark.parametrize("asked", OTHERS)
def test_nothing_is_pressed_on_another_title(app: FastAPI, tmux: FakeTmux, asked: str, above: str) -> None:
    """No item of Codex's between them."""
    assert Auto(app, tmux).look(above + asked[asked.index("• Running") :].split("\n", 1)[1].lstrip("\n")) == []


@pytest.mark.parametrize("name", ["EDIT_100X45", "EDIT_100X13"])
def test_an_edit_that_adds_a_command_s_title_is_an_edit(name: str) -> None:
    title = "Would you like to make the following edits?\n"
    screen = DIALOGS[name].replace(title, f"{title}\n  +Would you like to run the following command?\n  +$ rm it\n")
    assert "+Would" in screen
    found = CODEX.classify(screen, width=width(name))
    assert (found.rule, found.detail) == ("edit-approval", CODEX.classify(DIALOGS[name], width=width(name)).detail)


@pytest.mark.parametrize("above", ABOVE.values(), ids=ABOVE)
@pytest.mark.parametrize("name", APPROVED)
def test_a_permission_shows_what_it_asks_about_not_what_is_quoted_above_it(name: str, above: str) -> None:
    alone = CODEX.classify(DIALOGS[name], width=width(name))
    found = CODEX.classify(under(above, name), width=width(name))
    assert (found.state, found.rule, found.detail) == (alone.state, alone.rule, alone.detail)


def dialog_alone(name: str) -> str:
    """The dialog with none of the talk above it."""
    lines = DIALOGS[name].split("\n")
    items = [i for i, line in enumerate(lines) if line[:1] in ("•", "›") and line[2:4] != "1."]
    return "\n".join(lines[max(items, default=-1) + 1 :])


@pytest.mark.parametrize("name", [name for name in APPROVED if not name.startswith("MCP")])
def test_a_command_quoted_right_above_a_permission_leaves_it_to_the_owner(
    app: FastAPI, tmux: FakeTmux, name: str
) -> None:
    """With nothing at the pane's edge between them, which one asks cannot be told."""
    screen = QUOTED_COMMAND + dialog_alone(name).lstrip("\n")
    found = CODEX.classify(screen, width=width(name))
    assert found.state == AgentState.NEEDS_ANSWER and "$" not in (found.detail or "")
    assert Auto(app, tmux).look(screen) == []


@pytest.mark.parametrize("part", ["command", "reason"])
@pytest.mark.parametrize(
    "title",
    [
        "Would you like to make the following edits?",
        "Would you like to run the following command?\n\n  $ ls",
        "Do you want to approve network access",
    ],
)
def test_a_command_that_names_another_dialog_does_not_pass_for_it(
    app: FastAPI, tmux: FakeTmux, title: str, part: str
) -> None:
    was = "  $ touch made-up.txt" if part == "command" else "to be written?"
    screen = DIALOGS["COMMAND_100X45"].replace(was, f"{was}\n  {title}\n", 1)
    assert title in screen
    found = CODEX.classify(screen, width=100)
    assert found.state == AgentState.NEEDS_ANSWER and "$" not in (found.detail or "")
    assert Auto(app, tmux).look(screen) == []


def test_network_access_is_not_the_command_quoted_above_it() -> None:
    asked = DIALOGS["COMMAND_100X45"].replace(
        "Would you like to run the following command?", "Do you want to approve network access to example.com?"
    )
    found = CODEX.classify(QUOTED_COMMAND + CALL + asked, width=100)
    assert (found.rule, "made-up-old" in (found.detail or "")) == ("network-approval", False)


QUOTED_EDIT = """\
  Would you like to make the following edits?

  Reason: a made-up older reason

  1. Yes, proceed (y)

"""


@pytest.mark.parametrize("between", ["", CALL], ids=["right above", "an item between"])
def test_an_edit_shows_its_own_reason_not_one_quoted_above_it(between: str) -> None:
    with_none = CODEX.classify(f"• It asks:\n\n{QUOTED_EDIT}{between}{dialog_alone('EDIT_100X45')}", width=100)
    assert (with_none.rule, with_none.detail) == ("edit-approval", None)
    found = CODEX.classify(f"• It asks:\n\n{QUOTED_EDIT}{between}{screens.CODEX_EDITS}", width=100)
    assert found.rule == "edit-approval" and (found.detail or "").startswith("Reason: The model wants")


@pytest.mark.parametrize("above", ["", "• Done.\n\n", "› look at this\n\n"], ids=["alone", "a reply", "a message"])
@pytest.mark.parametrize("offer", [screens.CODEX_RATE_LIMIT_OFFER, screens.CODEX_RATE_LIMIT_OFFER_PRESS])
def test_the_offer_near_the_rate_limit_waits_for_the_owner_wherever_it_is(offer: str, above: str) -> None:
    for cursor in (False, None):
        found = CODEX.classify(above + offer, width=100, cursor=cursor)
        assert (found.state, found.rule) == (AgentState.NEEDS_ANSWER, "rate-limit-model")
        assert [option.key for option in found.options] == ["1", "2", "3"]
