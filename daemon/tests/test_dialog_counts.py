"""A dialog is read where it is, however tall: its choices, the panel it is framed in, what it is about and its tool.
No count of lines says how far to look. The same words quoted in the conversation or in a draft are no dialog."""

import hashlib
import logging
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.hooks.events import HookEvent
from muxtower.matching import TIMED_OUT
from muxtower.runtimes.models import APPROVABLE_STATES, AgentState
from muxtower.runtimes.spec import Runtime, load_runtimes
from tests import screens
from tests.fakes import FakePane, FakeTmux, drawn_width
from tests.test_typed_answers import Dialog, answer, question

CLAUDE = load_runtimes(None)["claude-code"]
CODEX = load_runtimes(None)["codex"]
WIDTH = 100
LONG_BODY = "".join(f"  Step {n} of the demo tour\n" for n in range(1, 51))
# A list a reply quotes, with a later item under it, and no input box known to show.
OLD_LIST = "● It asked:\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n● Then I went on.\n  And on.\n"
QUOTED = [screens.QUOTED_UNDER_AN_ITEM, screens.TALL_QUOTED_UNDER_AN_ITEM]


def _adopt(app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux) -> tuple[str, FakePane]:
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    return client.get("/v1/sessions", headers=auth).json()[0]["id"], pane


def _asked_by_a_hook(app: FastAPI, tmux: FakeTmux) -> tuple[str, FakePane]:
    """A session whose hook said, long enough ago, that a dialog waits."""
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    with app.state.sessions.repo.db.connect() as conn:
        token = hashlib.sha256(b"t").hexdigest()
        conn.execute("UPDATE sessions SET hook_token_hash = ? WHERE id = ?", (token, record.id))
    app.state.sessions.apply_hook(record.id, "t", HookEvent(hook_event_name="PermissionRequest", tool_name="Bash"))
    app.state.sessions.live[record.id].hook.at = time.monotonic() - 2
    return record.id, pane


# --- choices --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("screen", [screens.TALL_LIST, screens.TALL_LIST_NO_NUMBERS], ids=["numbered", "no-numbers"])
def test_every_choice_of_a_tall_list_is_read_both_ways(screen: str) -> None:
    found, menu = CLAUDE.classify(screen, width=WIDTH), CLAUDE.parse_menu(screen)
    assert menu is not None and found.menu is not None
    assert [(o.key, o.label) for o in menu.options] == [(str(n), f"Page {n}") for n in range(1, 61)]
    assert menu.options == found.menu.options and menu.cursor == found.menu.cursor == 49


@pytest.mark.parametrize("cursor", [40, 60], ids=["middle", "end"])
def test_a_list_whose_first_choices_are_off_the_screen_offers_none(app: FastAPI, tmux: FakeTmux, cursor: int) -> None:
    """In a pane of 40 rows, each choice would be keyed by its place among those that show: another one."""

    def shown(at: int) -> str:
        rows = [f" {'❯' if n == at else ' '} Page {n}" for n in range(1, 61)]
        return "\n".join(["a custom theme no rule recognises", *rows][-40:]) + "\n"

    sid, pane = _asked_by_a_hook(app, tmux)
    for at in (cursor, cursor - 1):  # moved between two reads
        pane.screen = shown(at)
        assert CLAUDE.parse_menu(pane.screen) is None
        for option in (None, "1"):
            with pytest.raises(Conflict):
                app.state.approvals.approve(sid, option)
    assert pane.sent == []


def test_a_dialog_a_rule_tells_keeps_choices_numbered_from_one_without_its_question(tmp_path: Path) -> None:
    rule = '[[rules]]\nname = "gate"\nstate = "needs_answer"\npattern = "Made-up footer"\n'
    (tmp_path / "acme.toml").write_text('name = "acme"\nbinary = "acme"\n' + rule)
    runtime = load_runtimes(tmp_path)["acme"]
    for rows, read in (
        (" ❯ 1. Page 1\n   2. Page 2\n", True),
        (" ❯ 2. Page 2\n   3. Page 3\n", False),
        (" ❯ Page 1\n   Page 2\n", False),
    ):
        found = runtime.classify(rows + "\nMade-up footer\n")
        assert found.rule == "gate" and bool(found.options) is read, rows
        assert runtime.parse_menu(rows) is None  # no rule told this one


def test_a_choice_wrapped_off_the_top_of_the_screen_is_no_question() -> None:
    assert CLAUDE.parse_menu("     its last words, wrapped\n ❯ Page 2\n   Page 3\n") is None


def test_a_numbered_list_with_no_first_choice_on_the_screen_offers_none() -> None:
    assert CLAUDE.parse_menu("\n".join(screens.TALL_LIST.splitlines()[30:]) + "\n") is None


def test_a_list_with_a_later_item_under_it_is_none() -> None:
    assert CLAUDE.parse_menu(OLD_LIST) is None


@pytest.mark.parametrize("more", [5, 60])
def test_a_quoted_list_with_more_of_the_reply_under_it_is_none(more: int) -> None:
    quoted = " Do you want to proceed?\n ❯ 1. Yes\n   2. No\n" + "".join(f"  word {n}\n" for n in range(more))
    assert CLAUDE.parse_menu("● It asked:\n" + quoted) is None
    assert CLAUDE.parse_menu(quoted) is None  # the item it is in starts above the screen


@pytest.mark.parametrize("option,moves", [("1", ["Up"] * 49), ("60", ["Down"] * 10)])
def test_the_first_and_the_last_choice_are_picked_on_a_dialog_only_a_hook_told(
    app: FastAPI, tmux: FakeTmux, option: str, moves: list[str]
) -> None:
    sid, pane = _asked_by_a_hook(app, tmux)
    rows = "".join(f" {'❯' if n == 50 else ' '} Page {n}\n" for n in range(1, 61))
    pane.screen = "a custom theme no rule recognises\n" + rows
    assert CLAUDE.classify(pane.screen).rule is None
    assert app.state.approvals.approve(sid, option).option == option
    assert pane.sent == [("key", key) for key in [*moves, "Enter"]]


def test_an_old_list_is_not_answered_for_a_dialog_only_a_hook_told(app: FastAPI, tmux: FakeTmux) -> None:
    sid, pane = _asked_by_a_hook(app, tmux)
    pane.screen = OLD_LIST
    for option in (None, "1"):
        with pytest.raises(Conflict):
            app.state.approvals.approve(sid, option)
    assert pane.sent == []


@pytest.mark.parametrize("label", ["Page 1", "Page 50"])
def test_a_question_of_many_choices_is_answered_to_its_first_and_last(label: str) -> None:
    for cursor in (0, 49):
        dialog = Dialog([question("Which demo page?", "Page", [f"Page {n}" for n in range(1, 51)])])
        dialog.cursor = cursor
        answer(dialog, [[label]], [None])
        assert dialog.done and dialog.sent == [[label]]


# --- the panel above the input box ----------------------------------------------------------------------------


def test_a_tall_panel_above_the_input_box_is_a_prompt() -> None:
    found = CLAUDE.classify(screens.TALL_TIP, width=drawn_width(screens.TALL_TIP))
    short = CLAUDE.classify(screens.AUTO_MODE_TIP, width=drawn_width(screens.AUTO_MODE_TIP))
    assert found.state in APPROVABLE_STATES and found.rule == "teach-auto-mode"
    assert [o.label for o in found.options] == ["Yes", "Not now", "Don't show again"]
    assert (found.detail, found.options) == (short.detail, short.options)


def test_a_tall_panel_is_approved_and_denied(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    sid, pane = _adopt(app, client, auth, tmux)
    pane.screen = screens.TALL_TIP
    assert client.post(f"/v1/sessions/{sid}/approve", json={"option": "2"}, headers=auth).status_code == 200
    assert pane.sent == [("key", "Down"), ("key", "Enter")]
    pane.sent.clear()
    assert client.post(f"/v1/sessions/{sid}/deny", headers=auth).status_code == 200
    assert pane.sent == [("key", "Escape")]


def test_a_tip_of_no_known_name_is_shown_with_no_choices(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    """A reply can quote a whole dialog there; read as idle, a message typed would answer the tip."""
    for screen in (screens.TALL_UNKNOWN_TIP, screens.TALL_UNKNOWN_TIP.replace(LONG_BODY, "")):
        found = CLAUDE.classify(screen, width=drawn_width(screen))
        assert found.state == AgentState.NEEDS_ANSWER and CLAUDE.cannot_name(found.rule)
        assert found.options == [] and found.cut and CLAUDE.parse_menu(screen) is None
    sid, pane = _adopt(app, client, auth, tmux)
    pane.screen = screens.TALL_UNKNOWN_TIP
    assert client.post(f"/v1/sessions/{sid}/approve", json={"option": "1"}, headers=auth).status_code == 409
    assert pane.sent == []
    assert client.post(f"/v1/sessions/{sid}/deny", headers=auth).status_code == 200
    assert pane.sent == [("key", "Escape")]


def test_a_panel_taller_than_the_pane_is_not_told_from_a_reply() -> None:
    """A known limit (`docs/design.md`): with its opening line off the screen it looks like a long reply's end."""
    panel, reply = (
        "\n".join(s.splitlines()[10:]) + "\n" for s in (screens.TALL_TIP, screens.TALL_QUOTED_UNDER_AN_ITEM)
    )
    for screen in (panel, reply):
        found = CLAUDE.classify(screen, width=WIDTH)
        assert found.state == AgentState.IDLE and found.options == [] and CLAUDE.parse_menu(screen) is None


def test_a_choice_at_the_panes_edge_is_no_message() -> None:
    """The cursor of a list drawn there looks like an echoed message, which has a blank line above it."""
    rows = "❯ Page 1\n  Page 2\n"
    assert CLAUDE.parse_menu("Pick a demo page\n" + rows) is not None
    assert CLAUDE.parse_menu("● Done.\n\n" + rows) is None


@pytest.mark.parametrize("screen", QUOTED, ids=["near", "far"])
def test_a_dialog_a_reply_quotes_above_the_input_box_is_none(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, screen: str
) -> None:
    found = CLAUDE.classify(screen, width=WIDTH)
    assert found.state == AgentState.IDLE and found.options == [] and CLAUDE.parse_menu(screen) is None
    sid, pane = _adopt(app, client, auth, tmux)
    pane.screen = screen
    assert client.post(f"/v1/sessions/{sid}/approve", json={"option": "1"}, headers=auth).status_code == 409
    assert client.post(f"/v1/sessions/{sid}/deny", headers=auth).status_code == 409  # Escape would interrupt it
    assert pane.sent == []


@pytest.mark.parametrize("text", [screens.TALL_TIP, screens.TALL_LIST], ids=["panel", "list"])
def test_a_dialog_a_draft_quotes_is_none(text: str) -> None:
    across = "─" * WIDTH
    draft = "\n".join("  " + line for line in text.splitlines())
    screen = f"● Done.\n\n{across}\n❯ What is this?\n{draft}\n{across}\n  ? for shortcuts\n"
    assert CLAUDE.classify(screen, width=WIDTH).state == AgentState.IDLE and CLAUDE.parse_menu(screen) is None


# --- what it is about -----------------------------------------------------------------------------------------


def test_a_long_command_is_told_from_its_first_line() -> None:
    found = CODEX.classify(screens.CODEX_TALL_COMMAND)
    assert found.rule == "command-approval" and (found.detail or "").startswith("$ echo step 1 of the demo build")


OWN_RULE = 'name = "claude-code"\n[[rules]]\nname = "own"\nstate = "needs_permission"\npattern = "Made-up gate"\n'
OWN_RULE += 'before = "question"\n'


def _own(tmp_path: Path) -> Runtime:
    (tmp_path / "claude-code.toml").write_text(OWN_RULE)
    return load_runtimes(tmp_path)["claude-code"]


def _gate(above: str) -> str:
    body = "".join(f"   line {n}\n" for n in range(1, 51))
    return f"{above}\n{'─' * WIDTH}\n Made-up gate\n\n{body}\n Do you want to go on?\n ❯ 1. Yes\n   2. No\n"


def test_an_owners_rule_gets_the_call_right_above_a_tall_dialog_however_long(tmp_path: Path) -> None:
    call = "● Bash(echo 1\n" + "".join(f"      echo {n}\n" for n in range(2, 31)) + "      echo 31)\n"
    found = _own(tmp_path).classify(_gate("● Read(demo.txt)\n\n" + call), width=WIDTH)
    assert (found.rule, found.tool_name) == ("own", "Bash")
    assert (found.detail or "").startswith("line 1\n")


def test_an_owners_rule_gets_no_tool_from_an_older_call(tmp_path: Path) -> None:
    found = _own(tmp_path).classify(_gate("● Bash(ls)\n\n● All done.\n"), width=WIDTH)
    assert (found.rule, found.tool_name) == ("own", None)


def test_every_shipped_detail_reads_a_very_tall_and_a_very_wide_dialog_in_time() -> None:
    """Nothing cuts the dialog down before they look: each finishes well within the time a pattern is given."""
    rows = "".join(f"   echo step {n} of the demo build\n" for n in range(2500))
    for shown in (screens.TALL_TIP, screens.CODEX_TALL_COMMAND, screens.PERMISSION, screens.AGY_COMMAND):
        for body in (rows, "   echo " + "x " * 50_000 + "\n", "   echo " + "x" * 100_000 + "\n"):
            head, tail = shown.split("\n", 3)[:3], shown.split("\n", 3)[3]
            text = "\n".join(head) + "\n" + body + tail
            for rt in load_runtimes(None).values():
                for pattern in [*rt.context_detail, *(p for each in rt.details.values() for p in each)]:
                    took = []
                    for _ in range(3):
                        started = time.perf_counter()
                        assert pattern.search(text) is not TIMED_OUT, pattern.name
                        took.append(time.perf_counter() - started)
                    assert min(took) < 0.05, f"{pattern.name} took {min(took) * 1000:.0f} ms"


# --- owners' files --------------------------------------------------------------------------------------------

COUNTS = "panel_lines = 3\n[menu]\nsearch_last_lines = 3\n[context]\nlast_lines = 3\ntool_lines = 1\n"
TABLES = (  # as a file that is no overlay has them, whole
    "[submit]\nbox = '^>(.*)'\n",
    "[send_queued]\nshown = 'to send now'\nbox_empty = '>'\nkeys = [{ key = \"C-s\" }]\n",
)
NAMED = ("panel_lines", "menu.search_last_lines", "context.last_lines", "context.tool_lines")
NAMED += ("submit.last_lines", "send_queued.last_lines")


@pytest.mark.parametrize(
    "name,head",
    [
        ("claude-code", ""),
        ("claude-code", 'replace = true\nbinary = "claude"\n'),
        ("acme", 'binary = "acme"\n'),
    ],
    ids=["overlay", "replace", "own"],
)
def test_a_count_in_an_owners_file_is_ignored_and_told_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, name: str, head: str
) -> None:
    tables = TABLES if head else ("[submit]\n", "[send_queued]\n")
    (tmp_path / f"{name}.toml").write_text(f'name = "{name}"\n{head}{"".join(tables)}')
    without = load_runtimes(tmp_path)[name].config
    (tmp_path / f"{name}.toml").write_text(
        f'name = "{name}"\n{head}{COUNTS}' + "".join(f"{table}last_lines = 5\n" for table in tables)
    )
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        assert load_runtimes(tmp_path)[name].config == without
    [said] = [r.getMessage() for r in caplog.records if "panel_lines" in r.getMessage()]
    assert f"{name}.toml" in said and all(setting in said for setting in NAMED)


def test_a_file_without_counts_is_told_nothing_and_a_rule_keeps_its_own(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rule = '[[rules]]\nname = "own"\nstate = "busy"\npattern = "at work"\nlast_lines = 2\n'
    (tmp_path / "acme.toml").write_text('name = "acme"\nbinary = "acme"\n' + rule)
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        runtime = load_runtimes(tmp_path)["acme"]
    assert not any("last_lines" in r.getMessage() for r in caplog.records)
    assert runtime.classify("x\nat work\n").rule == "own"
    assert runtime.classify("at work\nx\ny\n").rule is None


def _own_box(tmp_path: Path, layout: str = "") -> Runtime:
    text = (
        "name = \"acme\"\nbinary = \"claude\"\nprompt = '^─{8,}\\n❯[^\\n]*\\n─{8,}'\npanel_rule = '^─{8,}$'\n" + layout
    )
    rule = '[[rules]]\nname = "gate"\nstate = "needs_permission"\npattern = "Teach auto mode"\n'
    (tmp_path / "acme.toml").write_text(text + rule)
    return load_runtimes(tmp_path)["acme"]


@pytest.mark.parametrize("screen", [screens.TALL_TIP, screens.TALL_TIP.replace(LONG_BODY, "")])
def test_without_a_layout_a_panel_shows_its_state_and_offers_no_choice(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, screen: str
) -> None:
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        runtime = _own_box(tmp_path)
    found = runtime.classify(screen, width=WIDTH)
    assert (found.state, found.rule) == (AgentState.NEEDS_PERMISSION, "gate")
    assert found.options == [] and found.cut and found.more_choices and runtime.parse_menu(screen) is None
    [said] = [r.getMessage() for r in caplog.records if "no choices" in r.getMessage()]
    assert "acme.toml" in said and "[layout]" in said and "`item`" in said


def test_without_a_layout_a_panel_is_denied_and_never_approved(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    sid, pane = _adopt(app, client, auth, tmux)
    app.state.sessions.runtimes["claude-code"] = _own_box(tmp_path)
    pane.screen = screens.TALL_TIP
    for option in ({}, {"option": "1"}):
        assert client.post(f"/v1/sessions/{sid}/approve", json=option, headers=auth).status_code == 409
    assert pane.sent == []
    assert client.post(f"/v1/sessions/{sid}/deny", headers=auth).status_code == 200
    assert pane.sent == [("key", "Escape")]


def test_with_a_layout_the_same_panel_offers_its_choices(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    layout = "[layout]\nbottom = '❯'\nunder = '.|$'\nclosing = '─{8,}'\nabove = '─{8,}'\ncomposer = '❯'\nitem = '●'\n"
    with caplog.at_level(logging.WARNING, "muxtower.runtimes"):
        found = _own_box(tmp_path, layout).classify(screens.TALL_TIP, width=WIDTH)
    assert [o.key for o in found.options] == ["1", "2", "3"] and not found.cut
    assert not any("no choices" in r.getMessage() for r in caplog.records)
