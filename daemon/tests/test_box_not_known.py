"""An input box that is not seen (`BoxState.NOT_KNOWN`) is never typed at unseen: what teammates and muxtower send
waits, the owner is told why and can send it all the same (`terminal/service.py`)."""

import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import BoxInShell, BoxNotKnown, BoxTaken, Conflict, box_in_shell, box_not_known, box_taken
from muxtower.matching import TIMED_OUT
from muxtower.nodes.protocol import error_of, status_of
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.spec import ANSI, Runtime, load_runtimes
from muxtower.sessions.titles import Titles
from muxtower.sessions.unseen import NOTICE_SECONDS
from muxtower.terminal import service
from muxtower.terminal.models import Sender, SendInput
from tests import codex_captures, dialog_captures, named_captures, screens, shell_captures
from tests.fakes import EMPTY_BOX, FakePane, FakeTmux
from tests.test_first_message import Started, _arrived_once
from tests.test_mcp_fresh_start import _call
from tests.test_mcp_fresh_start import team as fresh_team  # noqa: F401 - a fixture
from tests.test_submit import RULE, box, launch
from tests.test_task_box import team, typed
from tests.test_teams import _tool

RUNTIMES = load_runtimes(None)
HINT = "› Ask Codex to do anything"  # the samples have no colours: an agent draws it faint
FAINT = "› \x1b[2mAsk Codex to do anything\x1b[0m"

# --- every sample of an agent idle, at work or after an error, with nothing to answer on it ---------------------------

NO_BOX = "no input box is drawn on it"
OLD_BOX = "the box of an older Claude Code ('> ', no rules), which is not read: what is sent to it waits, and says so"
PANEL = "the agent's own panel covers the box"
QUOTES = "a draft that quotes a dialog is not told from the dialog"
NOT_KNOWN = {
    "screens.BUSY": NO_BOX,
    "screens.STATUS_BAR_ONLY": NO_BOX,
    "screens.BUSY_QUOTING_MENU_NO_BOX": NO_BOX,
    "screens.IDLE": OLD_BOX,
    "screens.LONG_IDLE": OLD_BOX,
    "screens.TRANSCRIPT_VIEW": "its transcript view (ctrl+o) covers the box",
    "screens.PANEL_CONFIG": PANEL,
    "screens.PANEL_CONFIG_BOXED_SEARCH": PANEL,
    "screens.PANEL_PERMISSIONS": PANEL,
    "screens.PANEL_STATUS": PANEL,
    "screens.PANEL_USAGE": PANEL,
    "codex_captures.DRAFT_100X45": QUOTES,
    "codex_captures.DRAFT_100X13": QUOTES,
    "codex_captures.DRAFT_45X13": QUOTES,
}
TAKEN = {
    "screens.QUEUED_DRAFT": "half a message typed",
    "screens.TYPED_ANSI": "words typed",
    "screens.CODEX_IMAGE_DRAFT": "a picture and words",
    **{f"shell_captures.{by}_DRAFT_{wide}": "a mark in a draft" for by in ("CLAUDE", "CODEX") for wide in (45, 110)},
}


SHELL = [name for name in vars(shell_captures) if any(kind in name for kind in ("_EMPTY_", "_COMMAND_", "_LONG_"))]
STATES = {
    **dict.fromkeys(NOT_KNOWN, BoxState.NOT_KNOWN),
    **dict.fromkeys(TAKEN, BoxState.TAKEN),
    **{f"shell_captures.{name}": BoxState.SHELL for name in SHELL},
}


def samples() -> dict[str, tuple[Runtime, str]]:
    found = {}
    for module in (screens, dialog_captures, named_captures, codex_captures, shell_captures):
        for name, text in vars(module).items():
            if not isinstance(text, str) or "\n" not in text or not name.isupper() and not name[-1].isdigit():
                continue
            if name.startswith(("__", "AGY_", "OPENCODE_")):  # in `test_box_without_submit.py`
                continue
            codex = module is codex_captures or name.startswith("CODEX_")
            runtime = RUNTIMES["codex" if codex else "claude-code"]
            if runtime.classify(ANSI.sub("", text)).state.value in ("idle", "busy", "error"):
                found[f"{module.__name__.rpartition('.')[2]}.{name}"] = runtime, text.replace(HINT, FAINT)
    return found


SAMPLES = samples()


@pytest.mark.parametrize("name", SAMPLES)
def test_every_idle_and_busy_sample_is_an_empty_box_or_says_why_not(name: str) -> None:
    """A new sample whose box is not read fails here: read it, or say why it is not."""
    runtime, text = SAMPLES[name]
    assert runtime.box_state((text, None)) is STATES.get(name, BoxState.EMPTY)


def test_the_named_samples_exist() -> None:
    assert STATES.keys() <= SAMPLES.keys() and len(SAMPLES) >= 50


# --- what is not known ------------------------------------------------------------------------------------------------

LONG = "\n".join(f"  line {n} of a draft" for n in range(60))
CLAUDE_TALL = f"{LONG}\n{RULE}\n  ⏵⏵ auto mode on (shift+tab to cycle)\n"  # its box opens above the screen
CLAUDE_UNSEEN = {
    "ctrl+o": screens.TRANSCRIPT_VIEW,
    "nothing drawn": "\n",
}
CODEX_UNSEEN = {
    "a draft taller than the pane": f"{LONG}\n{RULE}\n  a-model · ~/demo\n",
    "a draft that starts a list": f"• Done.\n\n{RULE}\n› 1. Fix the upload handler\n{RULE}\n  a-model · ~/demo\n",
    "a draft quoting a dialog": codex_captures.DRAFT_100X45,
    "the same, 13 lines high": codex_captures.DRAFT_100X13,
    "the same, on a phone": codex_captures.DRAFT_45X13,
}
UNSEEN = [("claude-code", how) for how in CLAUDE_UNSEEN] + [("codex", how) for how in CODEX_UNSEEN]


def unseen(runtime: str, how: str) -> str:
    return (CLAUDE_UNSEEN if runtime == "claude-code" else CODEX_UNSEEN)[how]


def post(client: TestClient, auth: dict[str, str], sid: str, **body: object) -> Any:
    return client.post(f"/v1/sessions/{sid}/input", json={"text": "hello", "enter": True, **body}, headers=auth)


def test_a_box_state_is_never_a_yes_or_a_no() -> None:
    for state in BoxState:
        with pytest.raises(TypeError):
            bool(state)


class Slow:
    """A pattern that runs out of time."""

    def match(self, _text: str) -> Any:
        return TIMED_OUT

    search = match


@pytest.mark.parametrize("field", ["bottom", "under", "closing", "above", "typed"])
def test_a_pattern_out_of_time_says_nothing_of_the_box(field: str) -> None:
    runtime = load_runtimes(None)["claude-code"]
    assert runtime.box_state((box("a draft"), None)) is BoxState.TAKEN
    setattr(runtime.layout, field, Slow())
    for text in ("a draft", ""):
        assert runtime.box_state((box(text), None)) is BoxState.NOT_KNOWN


def test_nor_does_one_that_would_say_it_takes_no_messages() -> None:
    runtime = load_runtimes(None)["codex"]
    empty = f"• Done.\n\n{FAINT}\n\n  status"
    assert runtime.box_state((empty, None)) is BoxState.EMPTY
    runtime.submit_disabled = [Slow()]  # type: ignore[list-item]
    assert runtime.box_state((empty, None)) is BoxState.NOT_KNOWN
    assert runtime.box_state((empty, None), message=False) is BoxState.EMPTY  # not asked, for a command


def test_nor_does_a_capture_that_failed() -> None:
    assert RUNTIMES["claude-code"].box_state(None) is BoxState.NOT_KNOWN


# A footer of keys that no rule knows, drawn right under the owner's message: a question, not an input box.
FOOTERS = (
    "enter to submit | esc to interrupt",
    "enter to submit answer | esc to cancel",
    "tab to add notes | enter to submit answer",
    "press enter to confirm or esc to cancel",
    "space to select · enter to continue",
    "↑/↓ to choose · enter to pick",
)


@pytest.mark.parametrize("footer", FOOTERS)
@pytest.mark.parametrize("gap", ["", "\n", "\n\n"])
@pytest.mark.parametrize("indent", ["  ", "    "])
def test_an_unknown_footer_under_the_owners_message_is_never_typed_at(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, footer: str, gap: str,
    indent: str,
) -> None:  # fmt: skip
    sid, pane = launch(client, auth, tmux, tmp_path, "codex")
    pane.screen = f"• Done.\n\n› please check the upload handler\n{gap}{indent}{footer}\n"
    for sender in Sender:
        with pytest.raises(Conflict):
            app.state.terminal.send(sid, SendInput(text="hello", enter=True), sender)
    assert pane.sent == []


# --- whose words they are ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("runtime", "how"), UNSEEN)
def test_nobodys_words_are_typed_at_a_box_that_is_not_seen(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, runtime: str, how: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, runtime)
    pane.screen = unseen(runtime, how)
    for sender in Sender:
        flagged = SendInput(text="hello", enter=True, box_unseen_ok=sender is not Sender.OWNER)
        with pytest.raises(BoxNotKnown):
            app.state.terminal.send(sid, flagged, sender)  # the owner's word is the owner's alone
    refused = post(client, auth, sid)
    assert refused.status_code == 409 and refused.json()["code"] == "input_box_not_known"
    assert "cannot be seen" in refused.json()["detail"] and pane.sent == []

    assert post(client, auth, sid, box_unseen_ok=True).status_code == 204
    assert pane.sent == [("text", "hello"), ("key", "Enter")]


@pytest.mark.parametrize("name", [name for name in SHELL if name.endswith("_45")])
def test_the_owners_word_is_no_way_into_shell_mode(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, name: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path, "codex" if name.startswith("CODEX") else "claude-code")
    pane.screen = getattr(shell_captures, name)
    assert app.state.terminal.box_state(sid) is BoxState.SHELL
    refused = post(client, auth, sid, box_unseen_ok=True)
    assert refused.json()["code"] == "input_box_shell" and "shell mode" in refused.json()["detail"] and pane.sent == []


def test_a_fresh_start_says_shell_mode_too(fresh_team: Any) -> None:  # noqa: F811
    from tests.test_fresh_start import _hook

    app, _, me, sid, pane, hooks = fresh_team
    pane.screen = shell_captures.CLAUDE_EMPTY_45
    with pytest.raises(BoxTaken, match="shell mode"):
        _call(app, me, sid)
    _hook(app, hooks, hook_event_name="UserPromptSubmit")
    with pytest.raises(BoxTaken, match="shell mode"):
        _call(app, me, sid, force=True)
    assert pane.sent == []


@pytest.mark.parametrize("screen", [box("half a draft"), CLAUDE_TALL], ids=["whole", "taller than the pane"])
def test_the_owners_word_is_no_way_past_a_draft(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, screen: str
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    pane.screen = screen
    refused = post(client, auth, sid, box_unseen_ok=True)
    assert refused.status_code == 409 and refused.json()["code"] == "input_box_taken" and pane.sent == []


def test_the_owners_commands_keys_and_answers_to_a_dialog_go_as_before(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    pane.screen = screens.TRANSCRIPT_VIEW
    assert post(client, auth, sid, text="/compact").status_code == 204
    assert client.post(f"/v1/sessions/{sid}/input", json={"key": "C-o"}, headers=auth).status_code == 204
    assert post(client, auth, sid, text="no enter", enter=False).status_code == 204
    app.state.terminal.send(sid, SendInput(text="1", enter=True), Sender.TEAM, into_dialog=True)
    assert [what for _, what in pane.sent] == ["/compact", "Enter", "C-o", "no enter", "1", "Enter"]
    pane.sent.clear()
    assert post(client, auth, sid, text="/srv/app fails to start").status_code == 409  # a path is no command
    assert pane.sent == []


UNRECOGNISED = "Made-up screen\n\n  Do the made-up thing?\n\n  yes / no\n"
COMMANDS = [
    *[("claude-code", command) for command in ("/compact", "/clear")],
    *[("codex", command) for command in ("/compact", "/clear", "/new")],
    *[("opencode", command) for command in ("/compact", "/new")],
]


@pytest.mark.parametrize(("runtime", "command"), COMMANDS)
@pytest.mark.parametrize("sender", [Sender.TEAM, Sender.MUXTOWER, Sender.HELD])
def test_nobody_elses_command_is_typed_at_a_box_that_is_not_seen(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, runtime: str, command: str,
    sender: Sender,
) -> None:  # fmt: skip
    """Its Enter could answer what is up there. The owner's own goes, and theirs goes once the box shows."""
    sid, pane = launch(client, auth, tmux, tmp_path, runtime)
    pane.screen = UNRECOGNISED
    app.state.terminal.sleep = lambda _: None
    body = SendInput(text=command, enter=True)
    with pytest.raises(BoxNotKnown):
        app.state.terminal.send(sid, body, sender)
    assert pane.sent == []
    assert post(client, auth, sid, text=command).status_code == 204
    assert pane.sent == [("text", command), ("key", "Enter")]
    pane.sent.clear()
    pane.screen = box("") if runtime == "claude-code" else EMPTY_BOX[runtime]
    app.state.terminal.send(sid, body, sender)
    assert pane.sent == [("text", command), ("key", "Enter")]


@pytest.mark.parametrize("command", ["/compact", "/clear"])
def test_an_agents_command_is_refused_with_what_to_do(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path, command: str
) -> None:
    """Not sent to send_task: a task is headed, and would be no command."""
    token, worker, pane = team(app, client, tmux, tmp_path)
    pane.screen = UNRECOGNISED
    said = _tool(client, token, "send_message", session_id=worker.id, text=command)
    assert "cannot be seen" in said and "Try again" in said and "send_task" not in said and pane.sent == []
    pane.screen = box("")
    _tool(client, token, "send_message", session_id=worker.id, text=command)
    assert pane.sent[:2] == [("text", command), ("key", "Enter")]


@pytest.mark.parametrize("notice", ["elicitation_dialog", "agent_needs_input", "permission_prompt"])
@pytest.mark.parametrize(
    ("tool", "args"),
    [
        *[("send_message", {"text": text}) for text in ("/compact", "/clear", "1")],
        ("approve", {}),
        ("approve", {"option": "1"}),
    ],
)
def test_an_agent_types_nothing_at_what_only_a_notice_reports(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path, tool: str, args: dict[str, str], notice: str
) -> None:
    """Claude Code says that it asks something, without questions, and no rule knows the screen."""
    from tests.test_fresh_start import _hook

    token, worker, pane = team(app, client, tmux, tmp_path)
    pane.screen = UNRECOGNISED
    app.state.monitor.tick()
    headers = {"Authorization": f"Bearer {pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": worker.id}
    _hook(app, headers, hook_event_name="Notification", notification_type=notice, message="Made-up words")
    now = app.state.directory.get(worker.id)
    assert now.on_prompt and not (now.pending and now.pending.questions)
    assert app.state.sessions.runtime_of(app.state.sessions.record(worker.id)).classify(UNRECOGNISED).rule is None
    said = _tool(client, token, tool, session_id=worker.id, **args)
    assert pane.sent == [], said


@pytest.mark.parametrize("notice", ["elicitation_dialog", "agent_needs_input", "permission_prompt"])
@pytest.mark.parametrize("read_again", [False, True])
def test_a_screen_last_read_as_working_does_not_name_a_notices_prompt(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path, notice: str, read_again: bool
) -> None:
    """The prompt comes up while the agent works: not read yet, or read with the spinner still above it."""
    from tests.test_fresh_start import _hook

    token, worker, pane = team(app, client, tmux, tmp_path)
    pane.screen = screens.BUSY
    app.state.monitor.tick()
    assert app.state.directory.get(worker.id).matched_rule == "working"
    headers = {"Authorization": f"Bearer {pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": worker.id}
    _hook(app, headers, hook_event_name="Notification", notification_type=notice, message="Made-up words")
    pane.screen = f"{screens.BUSY}\n{UNRECOGNISED}"
    if read_again:
        app.state.monitor.tick()
    now = app.state.directory.get(worker.id)
    said = _tool(client, token, "send_message", session_id=worker.id, text="1")
    assert pane.sent == [], said
    assert now.on_prompt and now.matched_rule is None  # the prompt's rule, and none knows it


def test_an_agents_command_never_answers_a_dialog_that_is_known(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path
) -> None:
    """Its Enter would pick what is marked there. A choice is an answer, and goes."""
    token, worker, pane = team(app, client, tmux, tmp_path)
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    assert app.state.directory.get(worker.id).on_prompt
    _tool(client, token, "send_message", session_id=worker.id, text="/compact")
    assert pane.sent == []
    _tool(client, token, "send_message", session_id=worker.id, text="1")
    assert pane.sent == [("text", "1"), ("key", "Enter")]


def test_a_rename_waits_for_the_box(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    sid, pane = launch(client, auth, tmux, tmp_path)
    titles = Titles(app.state.directory)
    pane.screen = UNRECOGNISED
    app.state.monitor.tick()
    titles.waiting[sid] = "Plan the launch"
    titles.flush()
    assert pane.sent == [] and titles.waiting == {sid: "Plan the launch"}
    pane.screen = box("")
    app.state.monitor.tick()
    titles.flush()
    assert pane.sent == [("text", "/rename Plan the launch"), ("key", "Enter")] and titles.waiting == {}


# --- looked for a moment, on the last capture alone -------------------------------------------------------------------


def looks(app: FastAPI, pane: FakePane, monkeypatch: pytest.MonkeyPatch, *shown: str) -> list[float]:
    """The pane shows each of these in turn, one more after every wait."""
    waits: list[float] = []
    coming = iter(shown)
    monkeypatch.setattr(service, "UNSEEN_SECONDS", 1.0)
    monkeypatch.setattr(service, "STARTING_SECONDS", 5.0)
    pane.screen = next(coming)

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        pane.screen = next(coming, pane.screen)

    app.state.terminal.sleep = sleep
    return waits


def test_a_box_a_redraw_hid_is_typed_into_once_it_is_back(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    sid, pane = launch(client, auth, tmux, tmp_path)
    waits = looks(app, pane, monkeypatch, "\n", "\n", box(""))
    assert post(client, auth, sid).status_code == 204 and len(waits) == 2
    pane.sent.clear()
    looks(app, pane, monkeypatch, "\n", box("a draft"))  # what the last look shows is what counts
    assert post(client, auth, sid).json()["code"] == "input_box_taken" and pane.sent == []


def test_one_just_started_is_given_longer(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    sid, pane = launch(client, auth, tmux, tmp_path)
    waits = looks(app, pane, monkeypatch, "\n")
    assert post(client, auth, sid).status_code == 409 and sum(waits) == pytest.approx(5.0)
    monkeypatch.setattr(service, "STARTED_SECONDS", -1.0)
    waits.clear()
    assert post(client, auth, sid).status_code == 409 and sum(waits) == pytest.approx(1.0)
    waits.clear()
    with pytest.raises(BoxNotKnown):  # known not to be seen: a task's later rounds hold up no other
        app.state.terminal.send(sid, SendInput(text="hello", enter=True), Sender.TEAM)
    assert waits == []


def test_one_capture_right_before_the_keys_decides(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    sid, _ = launch(client, auth, tmux, tmp_path)
    did: list[str] = []
    for name in ("capture_box", "send_text", "send_key"):
        real = getattr(tmux, name)
        monkeypatch.setattr(tmux, name, lambda *a, _r=real, _n=name: (did.append(_n), _r(*a))[1])
    app.state.terminal.send(sid, SendInput(text="hello", enter=True), Sender.TEAM)
    assert did == ["capture_box", "send_text", "send_key"]


# --- never silent -----------------------------------------------------------------------------------------------------


class Later:
    """A clock the test moves on."""

    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_a_task_waits_and_its_sender_is_told_once(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    token, worker, pane = team(app, client, tmux, tmp_path)
    tasks, clock = app.state.team_tasks, Later()
    tasks.clock = clock
    lead = next(p for p in tmux.panes.values() if p is not pane)
    pane.screen = secret = "  made-up words of a draft\n"
    for text in ("Add retries.", "Then its tests."):
        _tool(client, token, "send_task", to="worker", text=text)
    with caplog.at_level(logging.INFO):
        for _ in range(3):
            tasks.deliver()
        assert typed(pane) == [] and typed(lead) == []
        shown = client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json()
        assert [t["status"] for t in shown] == ["held"] * 2  # never said to be delivered
        assert {t["held_reason"] for t in shown} == {"input_box_not_known"}  # what waits behind it too
        assert all("cannot be seen" in t["held_note"] for t in shown)
        assert "cannot be seen" in _tool(client, token, "my_team")
        assert tasks.unseen.next_due() == NOTICE_SECONDS
        clock.now += NOTICE_SECONDS
        for _ in range(3):
            tasks.deliver()
    told = typed(lead)
    assert len(told) == 2 and all("waits" in t and "Do not send it again" in t for t in told)
    assert tasks.unseen.next_due() is None and typed(pane) == []
    [line] = [r.getMessage() for r in caplog.records if "cannot be seen" in r.getMessage()]
    assert worker.id in line and "made-up words" not in caplog.text and secret not in caplog.text

    pane.screen = box("half a draft")  # seen now, and another reason to wait
    tasks.deliver()
    reasons = [t["held_reason"] for t in client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json()]
    assert sorted(reasons, key=str) == [None, "input_box"]
    pane.screen = box("")
    tasks.deliver()
    assert [t.rpartition("] ")[2] for t in typed(pane)] == ["Add retries.", "Then its tests."]


def test_a_task_for_a_box_in_shell_mode_says_so_until_it_is_left(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    token, worker, pane = team(app, client, tmux, tmp_path)
    shown = lambda: client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json()[0]  # noqa: E731
    pane.screen = shell_captures.CLAUDE_EMPTY_45
    _tool(client, token, "send_task", to="worker", text="Add retries.")
    app.state.team_tasks.deliver()
    assert (shown()["status"], shown()["held_reason"]) == ("held", "input_box_shell")
    assert "shell mode" in shown()["held_note"] and "holds text" not in shown()["held_note"]
    assert "shell mode" in _tool(client, token, "my_team") and pane.sent == []
    pane.screen = box("half a draft")
    app.state.team_tasks.deliver()
    assert shown()["held_reason"] == "input_box"
    pane.screen = box("")
    app.state.team_tasks.deliver()
    assert shown()["status"] == "delivered"


def test_the_owner_is_told_of_their_own_task(app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path) -> None:
    _, worker, pane = team(app, client, tmux, tmp_path)
    tasks, clock, told = app.state.team_tasks, Later(), []
    tasks.clock, tasks.waiting = clock, told.append
    pane.screen = screens.TRANSCRIPT_VIEW
    tasks.send(None, "phone", worker.id, "Look at the log.")
    tasks.deliver()
    assert told == []
    clock.now += NOTICE_SECONDS
    tasks.deliver()
    tasks.deliver()
    assert [t.to_id for t in told] == [worker.id]


def test_an_agents_message_is_refused_and_sent_to_send_task(
    app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path
) -> None:
    token, worker, pane = team(app, client, tmux, tmp_path)
    pane.screen = screens.TRANSCRIPT_VIEW
    said = _tool(client, token, "send_message", session_id=worker.id, text="hello")
    assert "cannot be seen" in said and "send_task" in said and pane.sent == []


def test_the_refusal_keeps_its_kind_across_a_nodes_link() -> None:
    refused = BoxNotKnown()
    over = error_of(status_of(refused), str(refused), refused.response.model_dump(mode="json"))
    assert box_not_known(refused) and box_not_known(over) and not box_taken(over)
    shell = BoxInShell("x")
    over = error_of(status_of(shell), str(shell), shell.response.model_dump(mode="json"))
    assert box_in_shell(over) and box_taken(over) and not box_in_shell(BoxTaken("x"))
    assert not box_not_known(BoxTaken("x")) and not box_not_known(Conflict("a dialog is up"))


# --- what is held -----------------------------------------------------------------------------------------------------


def held_through_a_dialog(app: FastAPI, tmux: FakeTmux, *texts: str) -> Started:
    s = Started(app, tmux, images=[])
    s.shows(dialog_captures.BASH)
    assert [s.says(text) for text in texts] == [202] * len(texts)
    return s


def test_what_was_held_for_a_dialog_goes_on_waiting_for_the_box(app: FastAPI, tmux: FakeTmux) -> None:
    directory, told, clock = app.state.directory, [], Later()
    directory.box_unseen, directory.unseen.clock = told.append, clock
    # A permission's text is the owner's to send again: an auto-delivered one is what is meant here.
    s = Started(app, tmux)
    s.shows("\n", ticks=3)
    [held] = s.held()
    assert (held["delivery"], held["box_unseen"]) == ("auto", True) and told == []
    clock.now += NOTICE_SECONDS
    s.shows("\n", ticks=3)
    assert told == [s.id] and s.pane.sent == []
    s.ready()
    _arrived_once(s)
    assert not directory.unseen.waits(s.id)


def test_a_message_let_through_a_dialog_waits_in_its_place(app: FastAPI, tmux: FakeTmux) -> None:
    from muxtower.sessions.held import HeldInput

    s = Started(app, tmux, images=[])
    waiting = {str(n): HeldInput(SendInput(text=f"message {n}", enter=True), True) for n in (1, 2)}
    app.state.directory._held[s.id] = dict(waiting)
    s.shows(screens.TRANSCRIPT_VIEW, ticks=3)
    assert s.pane.sent == [] and [(h["delivery"], h["box_unseen"]) for h in s.held()] == [("auto", True)] * 2
    s.ready()
    assert s.texts() == ["message 1", "message 2"] and s.held() == []


def test_the_owners_word_is_not_kept_with_a_message_that_is_held(app: FastAPI, tmux: FakeTmux) -> None:
    """Send anyway pressed while a dialog had come up: the later Send meets a screen that word was not given for."""
    s = Started(app, tmux, images=[])
    s.shows(screens.PLAN)
    asked = {"text": "hi", "enter": True, "box_unseen_ok": True}
    assert s.client.post(f"/v1/sessions/{s.id}/input", headers=s.auth, json=asked).status_code == 202
    [held] = app.state.directory._held[s.id].values()
    assert held.body.text == "hi" and held.body.box_unseen_ok is None
    s.shows(screens.TRANSCRIPT_VIEW)
    [shown] = s.held()
    where = f"/v1/sessions/{s.id}/held-inputs/{shown['id']}/send"
    refused = s.client.post(where, headers=s.auth)
    assert refused.status_code == 409 and refused.json()["code"] == "input_box_not_known"
    assert s.pane.sent == [] and [h["id"] for h in s.held()] == [shown["id"]]
    assert s.client.post(where, params={"box_unseen_ok": True}, headers=s.auth).status_code == 204
    assert s.pane.sent == [("text", "hi"), ("key", "Enter")]


def test_the_owner_can_send_a_first_message_all_the_same(app: FastAPI, tmux: FakeTmux) -> None:
    s = Started(app, tmux)
    s.shows(screens.TRANSCRIPT_VIEW, ticks=2)
    [held] = s.held()
    where = f"/v1/sessions/{s.id}/held-inputs/{held['id']}/type-now"
    refused = s.client.post(where, headers=s.auth)
    assert refused.status_code == 409 and refused.json()["code"] == "input_box_not_known"
    assert s.pane.sent == [] and [h["id"] for h in s.held()] == [held["id"]]
    assert s.client.post(where, params={"box_unseen_ok": True}, headers=s.auth).status_code == 204
    _arrived_once(s)


def test_the_audit_says_what_was_sent_anyway(app: FastAPI, tmux: FakeTmux) -> None:
    s = Started(app, tmux)  # its first message, held
    s.shows(screens.TRANSCRIPT_VIEW, ticks=2)
    ok, [held] = {"box_unseen_ok": True}, s.held()
    s.client.post(f"/v1/sessions/{s.id}/held-inputs/{held['id']}/type-now", params=ok, headers=s.auth)
    for body in ({}, ok):
        post(s.client, s.auth, s.id, **body)
    s.shows(screens.PLAN)
    post(s.client, s.auth, s.id, **ok)  # held: it goes later, and not on that word
    s.shows(screens.TRANSCRIPT_VIEW)
    [held] = s.held()
    s.client.post(f"/v1/sessions/{s.id}/held-inputs/{held['id']}/send", params=ok, headers=s.auth)
    s.client.post(f"/v1/sessions/{s.id}/fresh-start", params=ok, headers=s.auth)
    s.shows(box(""))
    post(s.client, s.auth, s.id)
    with app.state.audit.db.connect() as conn:
        rows = conn.execute("SELECT action, detail FROM audit_log WHERE session_id = ? ORDER BY id", (s.id,)).fetchall()
    what = "text chars=5 enter=True"
    said = [(action, detail) for action, detail in rows if action != "create"]
    assert said[:5] == [
        ("typed held input", "anyway"),
        ("input failed", f"status=409 {what}"),
        ("input", f"{what} anyway"),
        ("input", f"{what} held"),
        ("sent held input", "anyway"),
    ]
    assert said[-1] == ("input", what)


# --- a fresh start ----------------------------------------------------------------------------------------------------


def test_a_fresh_start_is_refused_before_anything_is_interrupted(fresh_team: Any) -> None:  # noqa: F811
    from tests.test_fresh_start import _hook

    app, _, me, sid, pane, hooks = fresh_team
    pane.screen = screens.TRANSCRIPT_VIEW
    with pytest.raises(BoxNotKnown, match="unseen, so nothing was done"):
        _call(app, me, sid)
    _hook(app, hooks, hook_event_name="UserPromptSubmit")
    with pytest.raises(BoxNotKnown):
        _call(app, me, sid, force=True)
    assert pane.sent == []


def test_the_owner_can_start_fresh_all_the_same(fresh_team: Any) -> None:  # noqa: F811
    app, _, _, sid, pane, _ = fresh_team
    _, token = app.state.tokens.create("a phone")
    client, auth = TestClient(app), {"Authorization": f"Bearer {token}"}
    pane.screen = screens.TRANSCRIPT_VIEW
    where, ok = f"/v1/sessions/{sid}/fresh-start", {"box_unseen_ok": True}
    for ask in (client.get, client.post):
        refused = ask(where, headers=auth)
        assert refused.status_code == 409 and refused.json()["code"] == "input_box_not_known"
    assert pane.sent == [] and client.get(where, params=ok, headers=auth).status_code == 200
    pane.screen = box("half a draft")
    assert client.post(where, params=ok, headers=auth).json()["code"] == "input_box_taken"
    pane.screen = screens.TRANSCRIPT_VIEW
    assert client.post(where, params=ok, headers=auth).status_code == 202  # not refused again as it is typed
    assert pane.sent == [("text", "/clear"), ("key", "Enter")]


def test_its_handover_waits_for_the_box(fresh_team: Any) -> None:  # noqa: F811
    from tests.test_fresh_start import _hook, _texts

    app, clock, me, sid, pane, hooks = fresh_team
    _call(app, me, sid)
    clock.advance(1)
    pane.screen = screens.TRANSCRIPT_VIEW
    _hook(app, hooks, hook_event_name="SessionStart", source="clear", session_id="conv-b")
    app.state.sessions.fresh_starts.tick()
    assert _texts(pane) == ["/clear"] and app.state.directory.get(sid).fresh_start is not None
    pane.screen = box("")
    app.state.sessions.fresh_starts.tick()
    assert len(_texts(pane)) == 2 and app.state.directory.get(sid).fresh_start is None
