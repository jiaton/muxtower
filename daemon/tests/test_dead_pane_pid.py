"""tmux 3.8 gives no pid for a dead pane (3.4 still does): it is known by its server, its id and muxtower's mark."""

import re
import subprocess
from dataclasses import dataclass, field

import pytest

from muxtower.infra.tmux import TmuxCli
from muxtower.terminal.ports import PaneRef

SERVER, MARK, PID = "4242:1700000000", "0a1b2c3d4e5f", "123"
SAID = "Error: Invalid MCP configuration"


@dataclass
class Tmux:
    """What `TmuxCli` asks of one pane, answered as tmux does: `if-shell -F` runs its command only when the
    comparison holds for the pane as it is by then (`now`), not as it was read."""

    pid: str
    dead: str = "1"
    now: dict[str, str] = field(default_factory=dict)
    ran: list[str] = field(default_factory=list)

    def values(self) -> dict[str, str]:
        server, _, started = SERVER.partition(":")
        shown = {"pid": server, "start_time": started, "pane_id": "%1", "pane_pid": self.pid, "pane_dead": self.dead}
        return {**shown, "MUXTOWER_SESSION_ID": MARK}

    def run(self, _socket: str, *args: str, **_: object) -> subprocess.CompletedProcess[str]:
        out = ""
        if args[0] == "if-shell":
            now = {**self.values(), **self.now}
            compared = re.fullmatch(r"#\{==:(.*),([^,]*)\}", args[-2])
            assert compared, args[-2]
            if re.sub(r"#\{(\w+)\}", lambda m: now[m[1]], compared[1]) == compared[2]:
                self.ran.append(args[-1].split()[0])
                out = f"{SAID}\n" if args[-1].startswith("capture-pane") else ""
        elif args[0] in ("display-message", "list-panes"):
            code = "1" if self.dead == "1" else ""
            fields = [
                "%1",
                "mxt-1",
                "sh",
                "/w",
                self.pid,
                "/s",
                "0",
                "0",
                "0",
                self.dead,
                code,
                "",
                SERVER,
                MARK,
                "failed",
            ]
            out = "\t".join(fields) + "\n"
        return subprocess.CompletedProcess([], 0, out, "")


def _cli(monkeypatch: pytest.MonkeyPatch, tmux: Tmux) -> TmuxCli:
    cli = TmuxCli()
    monkeypatch.setattr(cli, "_run", tmux.run)
    return cli


@pytest.mark.parametrize("pid", [PID, ""])
def test_a_dead_pane_is_closed_with_or_without_its_pid(monkeypatch: pytest.MonkeyPatch, pid: str) -> None:
    tmux = Tmux(pid)
    cli = _cli(monkeypatch, tmux)
    pane = cli.pane_info(PaneRef("s", "%1"))
    assert pane is not None and pane.dead
    cli.discard_dead(pane)
    assert tmux.ran == ["kill-pane"]


@pytest.mark.parametrize(
    "now",
    [
        {"pane_dead": "0", "pane_pid": "456"},  # respawned: it runs again
        {"MUXTOWER_SESSION_ID": "ffffffffffff"},  # another session's
        {"MUXTOWER_SESSION_ID": ""},  # nobody's
        {"start_time": "1700000999"},  # another server's, under the same id
        {"pane_id": "%2"},  # another pane of the same tmux session, which carries its mark too
    ],
)
@pytest.mark.parametrize("pid", [PID, ""])
def test_a_pane_that_is_another_one_by_now_is_never_closed(
    monkeypatch: pytest.MonkeyPatch, pid: str, now: dict[str, str]
) -> None:
    tmux = Tmux(pid, now=now)
    cli = _cli(monkeypatch, tmux)
    pane = cli.pane_info(PaneRef("s", "%1"))
    assert pane is not None
    cli.discard_dead(pane)
    assert tmux.ran == []


@pytest.mark.parametrize("pid", [PID, ""])
def test_a_pane_that_ran_again_and_died_is_told_apart_only_by_its_pid(
    monkeypatch: pytest.MonkeyPatch, pid: str
) -> None:
    tmux = Tmux(pid, now={"pane_pid": "456" if pid else ""})
    cli = _cli(monkeypatch, tmux)
    pane = cli.pane_info(PaneRef("s", "%1"))
    assert pane is not None
    cli.discard_dead(pane)
    assert tmux.ran == ([] if pid else ["kill-pane"])  # without one: dead, and the same session's, either way


def test_a_running_pane_without_a_pid_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    tmux = Tmux("", dead="0")
    cli = _cli(monkeypatch, tmux)
    pane = cli.pane_info(PaneRef("s", "%1"))
    assert pane is not None and not pane.dead
    cli.keep_failed(pane)
    assert (
        cli.started(PaneRef("s", "%1", launch_identity=(SERVER, int(PID), MARK))) == "its pane disappeared or changed"
    )
    assert tmux.ran == []


@pytest.mark.parametrize("other", [("9:99", MARK), (SERVER, "ffffffffffff")])
def test_a_dead_pane_of_another_server_or_session_is_not_the_one_started(
    monkeypatch: pytest.MonkeyPatch, other: tuple[str, str]
) -> None:
    tmux = Tmux("")
    started = PaneRef("s", "%1", launch_identity=(other[0], int(PID), other[1]))
    assert _cli(monkeypatch, tmux).started(started) == "its pane disappeared or changed"
    assert tmux.ran == []


@pytest.mark.parametrize("pid", [PID, ""])
def test_an_agent_that_exits_at_once_is_told_by_what_it_said(monkeypatch: pytest.MonkeyPatch, pid: str) -> None:
    tmux = Tmux(pid)
    started = PaneRef("s", "%1", launch_identity=(SERVER, int(PID), MARK))
    assert _cli(monkeypatch, tmux).started(started) == SAID
    assert tmux.ran == ["capture-pane", "kill-pane"]


def test_a_running_pane_with_another_pid_is_not_the_one_started(monkeypatch: pytest.MonkeyPatch) -> None:
    tmux = Tmux("456", dead="0")
    started = PaneRef("s", "%1", launch_identity=(SERVER, int(PID), MARK))
    assert _cli(monkeypatch, tmux).started(started) == "its pane disappeared or changed"
    assert tmux.ran == []
