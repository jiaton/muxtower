"""The input box of a session with a long name in a narrow pane: its top rule holds the name, and less of the rule than
the box is known by. Unseen, it passed for a box with nothing in it, and what was sent joined the owner's draft."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.held import HeldInput
from muxtower.terminal.models import SendInput
from tests import named_captures, screens
from tests.fakes import FakeTmux
from tests.test_task_box import team, typed
from tests.test_teams import _tool

CLAUDE = load_runtimes(None)["claude-code"]
RULE = "─" * 45
STATUS = "  ⏸ manual mode on · ? for shortcuts · ← f…"
CAPTURES = [named_captures.idle_35, named_captures.idle_44]


def top(letters: int) -> str:
    """The box's top rule at 45 columns with a name of so many letters, as in the captures: cut past 42."""
    name = ("Made-up worker with a name of " + "abcdefghijklmnop")[:letters]
    return "─" * (42 - letters) + f" {name} ─" if letters <= 42 else f" {name[:41]}… ─"


TOPS = [*(top(n) for n in range(34, 45)), *named_captures.last_lines]
DRAFTS = {
    "one line": "half a draft",
    "many lines": "\n  ".join(["half a draft", *(f"line {i} of it" for i in range(30)), "", "its end"]),
    "a dialog": "it said\n  " + named_captures.NAME44_45X45.strip().replace("\n", "\n  "),
}


def screen(above: str, draft: str = "", edge: str = RULE, status: str = STATUS) -> str:
    return f"● Done.\n\n✻ Worked for 3s\n\n{above}\n❯\u00a0{draft}\n{edge}\n{status}\n"


def test_the_made_up_rules_are_as_the_real_ones() -> None:
    assert {top(35), top(44)} != {top(34)} and all(top(n) in named_captures.last_lines or n < 38 for n in range(38, 42))
    for shown in CAPTURES:
        lines = shown.rstrip().split("\n")
        assert lines[-2] == RULE and lines[-4].endswith(" ─") and not lines[-4].startswith("─" * 8)


@pytest.mark.parametrize("shown", CAPTURES, ids=["35 letters", "44 letters"])
def test_a_real_box_is_found_and_its_draft_seen(shown: str) -> None:
    found = CLAUDE.classify(shown, width=45)
    assert (found.state, found.box_shown, found.options) == (AgentState.IDLE, True, [])
    assert CLAUDE.typed_text(shown) == "" and CLAUDE.composer_empty(shown)
    at = shown.rindex("❯")
    drafted = f"{shown[:at]}❯\u00a0half a draft{shown[shown.index(chr(10), at) :]}"
    assert CLAUDE.typed_text(drafted) == "half a draft" and not CLAUDE.composer_empty(drafted)


@pytest.mark.parametrize("above", TOPS)
def test_every_reader_finds_the_box_a_plain_rule_opens(above: str) -> None:
    for draft in ("", *DRAFTS.values()):
        named, plain = screen(above, draft), screen(RULE, draft)
        lines, same = named.rstrip().split("\n"), plain.rstrip().split("\n")
        assert CLAUDE.typed_text(named) == CLAUDE.typed_text(plain) == CLAUDE.typed_in(named)
        assert (CLAUDE.typed_text(named) or "").startswith(draft[:12]) and bool(CLAUDE.typed_text(named)) == bool(draft)
        assert CLAUDE.composer_empty(named) is (not draft)
        assert CLAUDE.box_at(lines) == CLAUDE.box_at(same)
        assert CLAUDE.queue_of(named) == CLAUDE.queue_of(plain)
        read, as_plain = CLAUDE.classify(named, width=45), CLAUDE.classify(plain, width=45)
        assert (read.state, read.options) == (as_plain.state, as_plain.options) == (AgentState.IDLE, [])
        assert read.box_shown is as_plain.box_shown
        assert read.box_shown or draft == DRAFTS["a dialog"]  # its quoted choices: only what is typed is known


@pytest.mark.parametrize("above", TOPS)
def test_ghost_text_is_no_draft(above: str) -> None:
    ghost = screen(above).replace("❯\u00a0", "❯\u00a0\x1b[2mTry a made-up thing\x1b[0m")
    assert CLAUDE.typed_text(ghost, (2, 5)) == CLAUDE.typed_text(ghost.replace(above, RULE), (2, 5)) == ""


@pytest.mark.parametrize("above", TOPS)
@pytest.mark.parametrize(
    ("work", "status"),
    [
        ("", "  esc to interrupt"),
        ("", "  ⏵⏵ auto mode on · esc to interrupt"),
        ("✻ Pondering… (41s · ↓ 2.1k tokens)\n\n", "  ⏵⏵ auto mode on (shift+tab to cycle) · es…"),
    ],
    ids=["a bare hint", "a hint", "a spinner over a hint cut short"],
)
def test_work_reads_busy(work: str, status: str, above: str) -> None:
    for draft in ("", DRAFTS["many lines"]):
        shown = f"● Said something.\n\n{work}{above}\n❯\u00a0{draft}\n{RULE}\n{status}\n"
        found, plain = CLAUDE.classify(shown, width=45), CLAUDE.classify(shown.replace(above, RULE), width=45)
        assert (found.state, found.rule) == (plain.state, plain.rule) and found.state == AgentState.BUSY


@pytest.mark.parametrize("line", ["! made-up command", "❯ 1. Yes\n  2. No"], ids=["shell mode", "a list of choices"])
def test_what_is_no_message_reads_as_under_a_plain_rule(line: str) -> None:
    named, plain = (screen(above).replace("❯\u00a0", line) for above in (top(35), RULE))
    read, as_plain = CLAUDE.classify(named, width=45), CLAUDE.classify(plain, width=45)
    assert (read.state, read.box_shown, read.options) == (as_plain.state, as_plain.box_shown, as_plain.options)
    assert CLAUDE.typed_text(named) == CLAUDE.typed_text(plain)


NO_BOX = {
    "one cell short": screen(top(35)[1:], "x"),
    "one cell long": screen("─" + top(36), "x", edge=RULE),
    "no edge": screen(top(35), "x").replace(RULE + "\n", ""),
    "a short edge": screen(top(35), "x", edge=RULE[1:]),
    "an edge with a name": screen(top(35), "x", edge="─" * 20 + " Made-up worker again ─ "),
    "indented": screen(top(35), "x").replace("\n", "\n  "),
    "the cursor indented": screen(top(35), "x").replace("❯", " ❯"),
    "a line between": screen(top(35) + "\n", "x"),
    # A joined emoji measures wider than it is drawn: such a box is not known.
    "a joined emoji": screen(named_captures.last_line_joined.lstrip("─"), "x"),
}


@pytest.mark.parametrize("shown", NO_BOX.values(), ids=NO_BOX)
def test_what_only_looks_like_it_is_no_box(shown: str) -> None:
    assert CLAUDE.classify(shown, width=45).box_shown is False and CLAUDE.typed_text(shown) is None


@pytest.mark.parametrize("name", ["BASHPLAIN_45X45", "EDIT_45X45", "NAME44_45X45"])
def test_a_dialog_above_it_is_not_asked(name: str) -> None:
    """A reply that quotes a dialog, the long-named box under it."""
    quoted = "● It said:\n  " + getattr(named_captures, name).strip().replace("\n", "\n  ")
    found = CLAUDE.classify(f"{quoted}\n\n{screen(top(44))}", width=45)
    assert (found.state, found.box_shown, found.options) == (AgentState.IDLE, True, [])


@pytest.mark.parametrize("draft", ["", "half a draft"], ids=["empty", "draft"])
@pytest.mark.parametrize("shown", CAPTURES, ids=["35 letters", "44 letters"])
@pytest.mark.parametrize("sent", ["owner", "task", "held"])
def test_nothing_joins_a_draft(
    app: FastAPI,
    client: TestClient,
    auth: dict[str, str],
    tmux: FakeTmux,
    tmp_path: Path,
    sent: str,
    shown: str,
    draft: str,
) -> None:
    token, worker, pane = team(app, client, tmux, tmp_path)
    at = shown.rindex("❯")
    pane.screen, pane.width = f"{shown[:at]}❯\u00a0{draft}{shown[shown.index(chr(10), at) :]}", 45
    app.state.monitor.tick()
    if sent == "owner":
        answer = client.post(f"/v1/sessions/{worker.id}/input", headers=auth, json={"text": "Hi", "enter": True})
        assert answer.status_code == (409 if draft else 204)
        assert not draft or "already holds text" in answer.text
    elif sent == "task":
        _tool(client, token, "send_task", to="worker", text="Hi")
        app.state.team_tasks.deliver()
        [task] = client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json()
        assert (task["status"], task["held_reason"]) == (("held", "input_box") if draft else ("delivered", None))
    else:
        app.state.directory._held[worker.id] = {"one": HeldInput(SendInput(text="Hi", enter=True), True)}
        app.state.directory.deliver_held()
        assert app.state.directory.held(worker.id) == (1 if draft else 0)
    assert len(typed(pane)) == (0 if draft else 1) and all(text.endswith("Hi") for text in typed(pane))


def test_the_box_of_a_short_name_is_read_as_before() -> None:
    assert CLAUDE.typed_text(screen(top(20), "x")) == "x" and CLAUDE.classify(screens.IDLE_BOX).box_shown is True
