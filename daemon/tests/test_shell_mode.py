"""An agent's input box in shell mode ("!" in the place of its sign) runs whatever is typed there as a command: nothing
is typed into it for anyone, though it is empty, and it is never left for its owner, who may have a command there."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Runtime, load_runtimes
from muxtower.sessions.held import HeldInput
from muxtower.sessions.models import CreateSession
from muxtower.terminal.models import SendInput
from tests import screens, shell_captures
from tests.fakes import FakeTmux
from tests.test_teams import _tool

RUNTIMES = load_runtimes(None)
NAMES = [name for name in vars(shell_captures) if name.startswith(("CLAUDE_", "CODEX_"))]
SHELL = [name for name in NAMES if not name.rsplit("_", 1)[0].endswith(("RAN", "DRAFT"))]
SIGNS = {"claude-code": "❯", "codex": "›"}


def of(name: str) -> tuple[Runtime, str, int]:
    """Its runtime, its screen and how wide its pane was."""
    runtime = RUNTIMES["claude-code" if name.startswith("CLAUDE") else "codex"]
    return runtime, getattr(shell_captures, name), int(name.rsplit("_", 1)[1])


def opened(screen: str, sign: str) -> str:
    """The same screen with its input box opened by `sign`."""
    lines = screen.split("\n")
    at = max(i for i, line in enumerate(lines) if line.startswith("!"))
    lines[at] = sign + lines[at][1:]
    return "\n".join(lines)


@pytest.mark.parametrize("name", SHELL)
def test_every_reader_finds_a_box_with_something_in_it(name: str) -> None:
    runtime, screen, width = of(name)
    typed = runtime.typed_text(screen)
    assert typed is not None and typed == runtime.typed_in(screen)
    said = " ".join(typed.split())
    assert said == "!" if "EMPTY" in name else said.startswith("! echo ")
    assert runtime.shell_mode(screen) and not runtime.composer_empty(screen)
    found = runtime.classify(screen, width=width)
    assert (found.state, found.box_shown, found.options) == (AgentState.IDLE, True, [])
    # Found wherever a message in the same place is.
    usual = opened(screen, SIGNS[runtime.name])
    assert runtime.box_at(screen.rstrip().split("\n")) == runtime.box_at(usual.rstrip().split("\n"))
    assert not runtime.shell_mode(usual)


@pytest.mark.parametrize("command", ["", "ls", "echo made-up\n  and more"])
def test_a_box_known_from_before_is_known_in_shell_mode(command: str) -> None:
    claude, shown = RUNTIMES["claude-code"], screens.IDLE_BOX.replace("❯ ", f"!\u00a0{command}")
    assert shown != screens.IDLE_BOX and " ".join((claude.typed_text(shown) or "").split()) == " ".join(
        f"! {command}".split()
    )
    assert claude.classify(shown).box_shown is True


@pytest.mark.parametrize("name", NAMES)
def test_every_capture_is_idle_with_its_box(name: str) -> None:
    runtime, screen, width = of(name)
    found = runtime.classify(screen, width=width)
    assert (found.state, found.box_shown) == (AgentState.IDLE, True)


@pytest.mark.parametrize("name", ["CLAUDE_EMPTY_45", "CLAUDE_NAMED_EMPTY_45", "CODEX_EMPTY_45"])
def test_an_empty_one_is_no_empty_box_in_colour_either(name: str) -> None:
    runtime, screen, _ = of(name)
    for drawn in (
        "\x1b[38;5;211m!\u00a0\x1b[7m\x1b[39m \x1b[0m",
        "\x1b[1m\x1b[38;5;9m!\x1b[0m",
        "! \x1b[2ma suggestion\x1b[0m",
    ):
        lines = screen.split("\n")
        at = max(i for i, line in enumerate(lines) if line.startswith("!"))
        lines[at] = drawn
        assert (runtime.typed_text("\n".join(lines), (2, at)) or "").startswith("!")


@pytest.mark.parametrize("name", [name for name in NAMES if name not in SHELL])
def test_after_a_command_or_with_a_mark_in_a_draft_it_is_a_box_as_ever(name: str) -> None:
    runtime, screen, width = of(name)
    assert not runtime.shell_mode(screen) and runtime.classify(screen, width=width).box_shown is True
    if "DRAFT" in name:
        assert (runtime.typed_text(screen) or "").strip() == "half a draft! and more"


@pytest.mark.parametrize("name", ["CLAUDE_RAN_45", "CLAUDE_DRAFT_110", "CODEX_RAN_45", "CODEX_DRAFT_110"])
@pytest.mark.parametrize("draft", ["! not a command", "a draft\n  ! with a line of it", "a draft\n  !"])
def test_a_draft_or_a_reply_that_starts_with_the_mark_reads_as_before(name: str, draft: str) -> None:
    runtime, screen, _ = of(name)
    sign = SIGNS[runtime.name]
    lines = screen.split("\n")
    at = max(i for i, line in enumerate(lines) if line.startswith(sign))
    said = ["! said a made-up reply", "  and more of it", ""]
    shown = "\n".join([*lines[: at - 1], *said, lines[at - 1], f"{sign} {draft}", *lines[at + 1 :]])
    assert not runtime.shell_mode(shown) and runtime.typed_text(shown) == draft


@pytest.mark.parametrize("name", ["CLAUDE_EMPTY_45", "CODEX_EMPTY_45"])
def test_the_mark_anywhere_but_in_the_box_is_none(name: str) -> None:
    runtime, screen, width = of(name)
    lines = screen.rstrip().split("\n")
    at = max(i for i, line in enumerate(lines) if line.startswith("!"))
    rule = lines[at + 1]
    for shown in (
        [*lines[:at], " !", *lines[at + 1 :]],  # indented
        [*lines[: at + 1], *lines[at + 2 :]],  # no edge under it
        [*lines[: at - 1], "! made-up", "  an answer", "", rule, SIGNS[runtime.name], rule, "  a status bar"],
    ):
        assert not runtime.shell_mode("\n".join(shown))
        assert not runtime.typed_text("\n".join(shown))


@pytest.mark.parametrize("name", [n for n in SHELL if n.endswith("_45")])
@pytest.mark.parametrize("sent", ["owner", "task", "held"])
def test_nothing_is_typed_into_it(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, sent: str, name: str
) -> None:
    runtime, screen, width = of(name)
    make = app.state.sessions.create
    lead = make(CreateSession(runtime="claude", cwd=str(tmp_path), name="lead"))
    worker = make(CreateSession(runtime=runtime.name, cwd=str(tmp_path), name="worker"))
    panes = {pane.info.session_name: pane for pane in tmux.panes.values()}
    token, pane = str(panes[lead.tmux_session].env["MUXTOWER_MCP_TOKEN"]), panes[worker.tmux_session]
    _tool(client, token, "set_role", role="worker", session_id=worker.id)
    pane.screen, pane.width = screen, width
    app.state.monitor.tick()

    def send() -> bool:
        """Whether it went."""
        if sent == "owner":
            url = f"/v1/sessions/{worker.id}/input"
            answer = client.post(url, headers=auth, json={"text": "Tidy up the notes", "enter": True})
            assert answer.is_success or (answer.status_code == 409 and "shell mode" in answer.text)
            return answer.is_success
        if sent == "task":
            if not client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json():
                _tool(client, token, "send_task", to="worker", text="Tidy up the notes")
            app.state.team_tasks.deliver()
            [task] = client.get(f"/v1/sessions/{worker.id}/tasks", headers=auth).json()
            assert (task["status"], task["held_reason"]) in (("held", "input_box_shell"), ("delivered", None))
            return bool(task["status"] == "delivered")
        text = SendInput(text="Tidy up the notes", enter=True)
        app.state.directory._held[worker.id] = {"one": HeldInput(text, True)}
        app.state.directory.deliver_held()
        return bool(app.state.directory.held(worker.id) == 0)

    before = list(pane.sent)
    assert not send() and pane.sent == before  # no key either: it is not left for them
    pane.screen = screen = getattr(shell_captures, name.split("_")[0] + "_RAN_45")
    pane.ansi = screen.replace("Ask Codex to do anything", "\x1b[2mAsk Codex to do anything\x1b[0m")
    app.state.monitor.tick()
    assert send() and len(pane.sent) > len(before)
