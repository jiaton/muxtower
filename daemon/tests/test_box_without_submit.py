"""The input box of an agent whose file has no `[submit]` (OpenCode, Antigravity) is read by its `[layout] typed`: the
same rules hold there as in `test_box_not_known.py`. An Enter at an unread screen of theirs approved an edit."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import BoxInShell, BoxNotKnown, BoxTaken, Conflict, EnterWithheld
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import ANSI, load_runtimes
from muxtower.sessions.models import CreateSession
from muxtower.terminal.models import Sender, SendInput
from tests import opencode_captures, screens
from tests.fakes import EMPTY_BOX, FakePane, FakeTmux
from tests.test_submit import RULE, launch
from tests.test_teams import _tool

RUNTIMES = load_runtimes(None)
OPENCODE = RUNTIMES["opencode"]
REAL = opencode_captures.COLOURED
EMPTY, TAKEN, NOT_KNOWN = BoxState.EMPTY, BoxState.TAKEN, BoxState.NOT_KNOWN

# Each made-up screen; one not named here fails below, until it is.
MADE_UP = {
    "AGY_READY": EMPTY,
    "AGY_BUSY": EMPTY,
    "AGY_QUEUED": EMPTY,
    "AGY_TASK": EMPTY,
    "AGY_QUOTA_CLOSED": EMPTY,
    "AGY_COMPLETIONS": TAKEN,  # "/br"
    "AGY_QUOTA_DIALOG": NOT_KNOWN,  # its empty box still shows, over the dialog
    "AGY_QUOTA_BANNER": NOT_KNOWN,  # no box is drawn on it
    **dict.fromkeys(("AGY_TRUST", "AGY_EDIT", "AGY_TOOL", "AGY_COMMAND", "AGY_QUESTION"), NOT_KNOWN),
    **dict.fromkeys(("AGY_QUESTION_FORM", "AGY_SIGN_IN", "OPENCODE_PERMISSION"), NOT_KNOWN),
    **dict.fromkeys(("OPENCODE_START", "OPENCODE_IDLE", "OPENCODE_WORKING"), EMPTY),
}
# OpenCode's own: what is no box is a dialog.
KINDS = {
    **dict.fromkeys(("start", "busy", "escaped", "retry", "quoted"), EMPTY),
    **dict.fromkeys(("draft", "lines", "wrap"), TAKEN),
    **dict.fromkeys(("shell-empty", "shell-command"), BoxState.SHELL),
}
COVERED = "wrap-45x13"  # its folder is drawn over the draft, and neither the box's edge nor its last line shows


def test_every_made_up_screen_is_named() -> None:
    shown = {name for name, text in vars(screens).items() if name.startswith(("AGY_", "OPENCODE_")) and "\n" in text}
    assert shown == MADE_UP.keys()


@pytest.mark.parametrize("name", MADE_UP)
def test_a_made_up_screen(name: str) -> None:
    runtime = RUNTIMES["antigravity" if name.startswith("AGY_") else "opencode"]
    screen = getattr(screens, name)
    assert runtime.box_state((screen, None)) is MADE_UP[name]
    assert runtime.composer_empty(screen) is (MADE_UP[name] is EMPTY)


@pytest.mark.parametrize("name", REAL)
def test_a_screen_of_opencodes_own(name: str) -> None:
    state = NOT_KNOWN if name == COVERED else KINDS.get(name.rpartition("-")[0], NOT_KNOWN)
    assert OPENCODE.box_state((REAL[name], None)) is state
    assert OPENCODE.composer_empty(REAL[name]) is (state is EMPTY)


# --- OpenCode's box ---------------------------------------------------------------------------------------------------


def in_box(name: str, *lines: str) -> str:
    """The screen with these on the lines above the agent and model, the sidebar beside them as it was."""
    rows = opencode_captures.SCREENS[name].split("\n")
    model = max(n for n, row in enumerate(rows) if "┃" in row and " · " in row)
    for n, words in enumerate(lines, start=model - len(lines)):
        assert "┃" in rows[n]
        at = rows[n].index("┃") + 3
        rows[n] = rows[n][:at] + words + rows[n][at + len(words) :]
    return "\n".join(rows)


@pytest.mark.parametrize("name", [n for n in REAL if n.startswith("quoted-")])
def test_a_draft_on_any_of_its_lines_is_one_beside_the_sidebar_too(name: str) -> None:
    for draft in (("x", "", ""), ("", "x", ""), ("", "", "x"), ("a", "", "b")):
        assert OPENCODE.box_state((in_box(name, *draft), None)) is TAKEN, draft


def test_words_of_the_sidebar_are_no_draft() -> None:
    rows = opencode_captures.SCREENS["quoted-160x45"].split("\n")
    edge = next(n for n, row in enumerate(rows) if "╹▀" in row)
    right = rows[edge].rindex("▀") + 1
    for n in range(edge - 4, edge):
        rows[n] = rows[n][:right].ljust(right) + "  Modified files"
    assert OPENCODE.box_state(("\n".join(rows), None)) is EMPTY


def test_a_draft_in_wide_characters_ends_where_the_box_does() -> None:
    rows = opencode_captures.SCREENS["quoted-160x45"].split("\n")
    edge = next(n for n, row in enumerate(rows) if "╹▀" in row)
    rows[edge - 3] = "  ┃  " + "発" * 50 + " " * 14 + "  Context"
    assert OPENCODE.typed_text("\n".join(rows)).strip() == "発" * 50  # type: ignore[union-attr]


def test_the_hint_counts_only_as_the_whole_draft() -> None:
    hint = 'Ask anything… "Fix a TODO in the codebase"'
    assert hint in opencode_captures.SCREENS["start-100x45"]
    for typed, state in ((hint, EMPTY), (f"{hint} now", TAKEN), (f"I {hint}", TAKEN), ("Ask anything", TAKEN)):
        screen = opencode_captures.SCREENS["start-100x45"].replace(hint, typed.ljust(len(hint)))
        assert OPENCODE.box_state((screen, None)) is state, typed


@pytest.mark.parametrize("name", [n for n in REAL if n.startswith(("question-", "edit-", "own-"))])
def test_a_box_drawn_in_the_conversation_over_a_dialog_is_not_the_one_that_shows(name: str) -> None:
    screen = f"{EMPTY_BOX['opencode']}\n\n{ANSI.sub('', REAL[name])}"
    assert OPENCODE.box_state((screen, None)) is NOT_KNOWN


@pytest.mark.parametrize("name", ["shell-command-100x13", "shell-command-45x13", "draft-100x13", "draft-45x13"])
def test_the_folder_drawn_over_the_boxs_edge_hides_neither_shell_mode_nor_a_draft(name: str) -> None:
    rows = opencode_captures.SCREENS[name].split("\n")
    edge = next(n for n, row in enumerate(rows) if "╹▀" in row)
    rows[edge] = "  ~/demo:master" + rows[edge].rstrip()[15:-7] + "1.18.30"
    assert "╹" not in rows[edge]
    assert OPENCODE.box_state(("\n".join(rows), None)) is KINDS[name.rpartition("-")[0]]


@pytest.mark.parametrize("name", [n for n in REAL if n.startswith("shell-")])
def test_no_word_of_anyones_goes_into_shell_mode(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "opencode")
    pane.screen = REAL[name]
    for sender in Sender:
        with pytest.raises(BoxInShell):
            app.state.terminal.send(sid, SendInput(text="Hi", enter=True, box_unseen_ok=True), sender)
    assert pane.sent == []


def test_a_draft_that_hides_the_boxs_last_lines_is_not_known_never_empty(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    """The limit of any draft taller than its pane: nothing says what the box holds, or that it is not in shell mode.
    Everyone's words wait but the owner's, once they say to send them anyway."""
    assert "╹" not in REAL[COVERED] and "Build" not in REAL[COVERED]
    assert OPENCODE.box_state((REAL[COVERED], None)) is NOT_KNOWN
    sid, pane = launch(client, auth, tmux, tmp_path, "opencode")
    pane.screen = REAL[COVERED]
    for sender in Sender:
        with pytest.raises(BoxNotKnown):
            app.state.terminal.send(sid, SendInput(text="Hi", enter=True), sender)
    assert pane.sent == []


def test_a_draft_that_ends_in_the_words_of_shell_mode_is_a_draft() -> None:
    assert OPENCODE.box_state((in_box("quoted-100x45", "", "Shell", ""), None)) is TAKEN


def test_a_last_line_that_names_no_model_is_not_known() -> None:
    """Another mode of its box, not seen yet, is not taken for the usual one."""
    screen = EMPTY_BOX["opencode"].replace("Build · some-model", "Another mode")
    assert OPENCODE.box_state((screen, None)) is NOT_KNOWN


# --- what is typed ----------------------------------------------------------------------------------------------------

DIALOGS = [
    *[("opencode", name) for name in ("edit-100x45", "edit-45x13", "long-100x45", "question-100x13", "own-45x13")],
    *[("antigravity", name) for name in ("AGY_EDIT", "AGY_QUESTION_FORM", "AGY_QUOTA_DIALOG")],
]


def screen_of(name: str) -> str:
    return REAL[name] if name in REAL else str(getattr(screens, name))


def typed(pane: FakePane) -> list[str]:
    return [what for kind, what in pane.sent if kind in ("text", "paste")]


@pytest.mark.parametrize(("runtime", "name"), DIALOGS)
def test_nothing_is_typed_at_a_dialog_no_rule_knew(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, runtime: str, name: str
) -> None:
    """The box alone holds it back: the terminal is asked past every rule for dialogs."""
    sid, pane = launch(client, auth, tmux, tmp_path, runtime)
    pane.screen = screen_of(name)
    send = app.state.terminal.send
    for sender in Sender:
        with pytest.raises(BoxNotKnown):
            send(sid, SendInput(text="Hi", enter=True), sender)
    for sender in (Sender.TEAM, Sender.MUXTOWER):  # not theirs to say
        with pytest.raises(BoxNotKnown):
            send(sid, SendInput(text="Hi", enter=True, box_unseen_ok=True), sender)
    for sender in (Sender.TEAM, Sender.MUXTOWER, Sender.HELD):  # a command is no answer to it
        with pytest.raises(BoxNotKnown):
            send(sid, SendInput(text="/compact", enter=True), sender, into_dialog=True)
    anyway = SendInput(text="Hi", enter=True, box_unseen_ok=True)
    for body, sender in (
        (SendInput(text="/compact", enter=True), Sender.OWNER),
        (SendInput(text="no enter"), Sender.TEAM),
        (anyway, Sender.OWNER),
    ):
        with pytest.raises(Conflict, match="it shows a dialog"):
            send(sid, body, sender)
    assert pane.sent == []
    send(sid, SendInput(text="1", enter=True), Sender.TEAM, into_dialog=True)
    assert typed(pane) == ["1"]


AGY_DRAFT = f"{RULE}\n> half a draft\n{RULE}\n? for shortcuts"


@pytest.mark.parametrize(
    ("runtime", "draft"),
    [("opencode", REAL["draft-100x45"]), ("antigravity", AGY_DRAFT)],
    ids=["opencode", "antigravity"],
)
def test_a_draft_is_never_joined_and_an_empty_box_takes_everyones(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, runtime: str, draft: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, runtime)
    pane.screen = draft
    for sender in Sender:
        with pytest.raises(BoxTaken):
            app.state.terminal.send(sid, SendInput(text="Hi", enter=True, box_unseen_ok=True), sender)
    assert pane.sent == []
    pane.screen = EMPTY_BOX["opencode" if runtime == "opencode" else "agy"]
    for sender in Sender:
        app.state.terminal.send(sid, SendInput(text="Hi", enter=True), sender)
    assert typed(pane) == ["Hi"] * len(Sender)


@pytest.mark.parametrize("size", ["100x45", "45x13"])
def test_a_first_message_goes_in_over_the_start_screens_hint(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, size: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "opencode")
    pane.screen = REAL[f"start-{size}"]
    app.state.terminal.send(sid, SendInput(text="Hi", enter=True), Sender.TEAM)
    assert typed(pane) == ["Hi"]


@pytest.mark.parametrize("runtime", ["opencode", "antigravity"])
def test_a_message_is_not_said_to_be_checked(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, runtime: str
) -> None:
    """Only the box before it: nothing proves that its Enter went, so none is pressed again."""
    sid, pane = launch(client, auth, tmux, tmp_path, runtime)
    app.state.terminal.send(sid, SendInput(text="Hi", enter=True))
    assert [what for _, what in pane.sent] == ["Hi", "Enter"]
    session = client.get(f"/v1/sessions/{sid}", headers=auth).json()
    assert session["capabilities"]["submit_checked"] is False


CUT = {  # Antigravity's sign-in and trust, their first rows out of sight
    f"{name}, {off} rows off": "\n".join(getattr(screens, name).splitlines()[off:])
    for name, off in (("AGY_SIGN_IN", 3), ("AGY_SIGN_IN", 4), ("AGY_TRUST", 1), ("AGY_TRUST", 2))
}


@pytest.mark.parametrize("name", CUT)
@pytest.mark.parametrize(
    ("tool", "args"), [("send_message", {"text": "1"}), ("approve", {}), ("approve", {"option": "1"})]
)
def test_an_agent_types_nothing_at_a_cut_sign_in_or_trust(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path, name: str, tool: str, args: dict[str, str]
) -> None:
    make = app.state.sessions.create
    lead = make(CreateSession(runtime="claude", cwd=str(tmp_path), name="lead"))
    worker = make(CreateSession(runtime="antigravity", cwd=str(tmp_path), name="worker"))
    panes = {pane.info.session_name: pane for pane in tmux.panes.values()}
    token, pane = str(panes[lead.tmux_session].env["MUXTOWER_MCP_TOKEN"]), panes[worker.tmux_session]
    pane.screen = CUT[name]
    app.state.monitor.tick()
    found = RUNTIMES["antigravity"].classify(CUT[name])
    if name.startswith("AGY_TRUST"):
        assert found.state == AgentState.NEEDS_TRUST and not found.options
    else:
        assert found.rule is None
    app.state.terminal.sleep = lambda _: None
    said = _tool(client, token, tool, session_id=worker.id, **args)
    assert pane.sent == [], said


@pytest.mark.parametrize("runtime", ["opencode", "antigravity"])
def test_a_file_that_does_not_say_how_to_read_the_box_is_typed_into_as_before(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, runtime: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, runtime)
    app.state.sessions.runtime_of(app.state.sessions.record(sid)).layout.typed = None
    pane.screen = "anything at all\n"
    app.state.terminal.send(sid, SendInput(text="hello", enter=True), Sender.TEAM)
    assert typed(pane) == ["hello"] and app.state.terminal.box_state(sid) is BoxState.EMPTY


DRAWN = {
    "antigravity": lambda text: f"{RULE}\n> {text}\n{RULE}\n? for shortcuts",
    "opencode": lambda text: EMPTY_BOX["opencode"].replace("  ┃\n  ┃\n  ┃\n", f"  ┃\n  ┃  {text}\n  ┃\n", 1),
}


@pytest.mark.parametrize("runtime", ["opencode"])
@pytest.mark.parametrize("around", ["", "theirs first ", "nothing drawn"])
def test_a_line_that_is_sent_only_alone(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runtime: str, around: str
) -> None:
    """Nothing tells later whether a message of theirs went: the look before its Enter is by the box alone."""
    assert RUNTIMES[runtime].config.submit is None
    session = app.state.sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path)))
    [pane] = tmux.panes.values()
    types, terminal, at = tmux.paste, app.state.terminal, [0.0]

    def typed(ref: object, text: str) -> None:
        types(ref, text)  # type: ignore[arg-type]
        if around != "nothing drawn":
            pane.screen = DRAWN[runtime](around + text)

    monkeypatch.setattr(tmux, "paste", typed)
    terminal.clock, terminal.sleep = lambda: at[0], lambda seconds: at.__setitem__(0, at[0] + seconds)
    pane.sent.clear()
    line = SendInput(text="a made-up line", enter=True)
    if around:
        with pytest.raises(EnterWithheld):
            terminal.send(session.id, line, Sender.TEAM, kept_once_sent=True)
        assert pane.sent == [("paste", "a made-up line")]
    else:
        terminal.send(session.id, line, Sender.TEAM, kept_once_sent=True)
        assert pane.sent == [("paste", "a made-up line"), ("key", "Enter")]
