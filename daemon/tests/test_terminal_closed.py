"""An agent that outlives its terminal: its session is neither ended nor interrupted while that same process runs. The
process table is made up; `tests/integration/test_left_running.py` closes a real pane."""

import os
import signal
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import AgentEnded, Conflict, Unavailable
from muxtower.infra import procfs
from muxtower.infra.reaper import ProcfsReaper
from muxtower.mcp.session_tools import ArchiveArgs
from muxtower.nodes.api import NodeApi
from muxtower.nodes.source import NodeSource
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Classification
from muxtower.sessions.held import HeldInput, HeldMessage
from muxtower.sessions.left_running import LOOK_AGAIN_SECONDS, LeftRunning
from muxtower.sessions.models import CreateSession
from muxtower.sessions.stopping import StopEscalation
from muxtower.terminal.models import SendInput
from muxtower.terminal.ports import PaneRef, Proc
from tests.fakes import FakePane, FakeTmux
from tests.test_submit import ASCII, Clock, box

SOCKET = "muxtower"
PANE, AGENT, SERVER = 5000, 5001, 5002  # the pane's process, the agent in it, a server the agent started
CONVERSATION = "11111111-2222-4333-8444-555555555555"


class Table:
    """The machine's processes: pid -> (mark, names, parent). `stubborn` ones survive SIGTERM."""

    def __init__(self) -> None:
        self.procs: dict[int, tuple[str, tuple[str, ...], int]] = {}
        self.stubborn: set[int] = set()
        self.sent: list[tuple[int, int]] = []
        self.reads: list[int] = []
        self.walks = 0
        self.now = 100.0
        self.ends_at: dict[int, float] = {}  # a process that ends by itself, when `now` gets there

    def family(self, pid: int) -> list[Proc]:
        self.walks += 1
        found = [Proc(p, 1.0, parent, names) for p, (_, names, parent) in self.procs.items()]
        return [p for p in found if p.pid >= pid]

    def wait(self, seconds: float) -> None:
        self.now += seconds
        for pid in [p for p, at in self.ends_at.items() if at <= self.now]:
            self.procs.pop(pid, None)

    def mark(self, pid: int) -> str | None:
        self.reads.append(pid)
        return self.procs[pid][0] if pid in self.procs else None

    def signal_same(self, pid: int, mark: str, sig: int) -> bool:
        if pid not in self.procs or self.procs[pid][0] != mark:
            return False
        self.sent.append((pid, sig))
        if sig == signal.SIGKILL or pid not in self.stubborn:
            del self.procs[pid]
        return True


@pytest.fixture
def table() -> Table:
    table = Table()
    table.procs = {PANE: ("a", ("sh",), 0), AGENT: ("b", ("claude",), PANE), SERVER: ("c", ("node",), AGENT)}
    return table


def _use(app: FastAPI, table: Table) -> FastAPI:
    sessions = app.state.sessions
    sessions.left = LeftRunning(sessions.repo, table, clock=lambda: table.now, sleep=table.wait)
    sessions.stopping = StopEscalation(table, sleep=lambda _: None, run=lambda work: work())
    return app


@pytest.fixture
def app(make_app: Callable[..., FastAPI], table: Table) -> FastAPI:
    return _use(make_app(), table)


def _start(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> tuple[str, FakePane]:
    made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="Plan the launch"))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == made.tmux_session)
    pane.info = replace(pane.info, pid=PANE)
    app.state.monitor.tick()
    return made.id, pane


def _close(tmux: FakeTmux, pane: FakePane, how: str) -> None:
    ref = PaneRef(SOCKET, pane.info.pane_id)
    if how == "dead":  # tmux 3.4: the program let go of the terminal
        tmux.die_untold(ref)
        return
    del tmux.panes[(SOCKET, pane.info.pane_id)]
    if how != "missing":
        tmux.servers[SOCKET] = None if how == "server gone" else "4343:1700009999"


def _state(app: FastAPI, sid: str) -> str:
    record = app.state.sessions.repo.get(sid)
    if record is None:
        return "ended"
    return (
        "interrupted" if record.interrupted_at else "closed" if app.state.sessions.get(sid).terminal_closed else "live"
    )


@pytest.mark.parametrize(
    ("how", "after"),
    [("missing", "ended"), ("server gone", "ended"), ("another server", "interrupted"), ("dead", "interrupted")],
)
def test_it_is_settled_only_once_its_agent_ended(
    app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path, how: str, after: str
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    clock = {"now": 100.0}
    app.state.monitor.clock = lambda: clock["now"]
    _close(tmux, pane, how)
    assert app.state.monitor.tick().sessions_changed  # said at once
    for _ in range(4):
        clock["now"] += 3600  # no time is long enough
        assert _state(app, sid) == "closed"
        assert not app.state.monitor.tick().sessions_changed
    del table.procs[AGENT]  # the pane's shell and the server the agent started still run: neither is the agent
    app.state.monitor.tick()
    if how == "dead":  # tmux is given its time to say how it ended, as before
        clock["now"] += 60
        app.state.monitor.tick()
    assert _state(app, sid) == after


def test_one_look_at_its_process_a_tick(app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path) -> None:
    _, pane = _start(app, tmux, tmp_path)
    app.state.monitor.tick()
    assert table.walks == 1  # looked for once per pane, not at every tick
    _close(tmux, pane, "missing")
    table.reads.clear()
    for _ in range(3):
        app.state.monitor.tick()
    assert table.reads == [AGENT] * 3 and table.walks == 1


@pytest.mark.parametrize("case", ["reused pid", "never seen", "unreadable"])
def test_without_proof_it_ends_as_before(app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path, case: str) -> None:
    if case == "unreadable":
        table.procs = {}
    sid, pane = _start(app, tmux, tmp_path)
    if case == "reused pid":
        table.procs[AGENT] = ("later", ("claude",), 1)
    elif case == "never seen":
        app.state.sessions.repo.note_agent_process(sid, None)
    _close(tmux, pane, "missing")
    app.state.monitor.tick()
    assert _state(app, sid) == "ended" and table.sent == []


def test_a_launched_agent_that_runs_under_another_name_is_the_panes_process(
    app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path
) -> None:
    table.procs = {PANE: ("a", ("node",), 0)}
    sid, pane = _start(app, tmux, tmp_path)
    table.now += LOOK_AGAIN_SECONDS  # its own binary, started a moment later, is looked for again
    table.procs[AGENT] = ("b", ("claude",), PANE)
    app.state.monitor.tick()
    del table.procs[PANE]
    _close(tmux, pane, "missing")
    app.state.monitor.tick()
    assert _state(app, sid) == "closed"


def test_an_adopted_panes_shell_is_not_its_agent(app: FastAPI, tmux: FakeTmux, table: Table) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.info = replace(pane.info, pid=PANE)
    app.state.monitor.tick()
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    assert f'"pid": {AGENT}' in (record.agent_process or "")
    del table.procs[AGENT]
    table.now += LOOK_AGAIN_SECONDS
    app.state.monitor.tick()
    assert app.state.sessions.repo.get(record.id).agent_process is None


def test_it_is_known_after_a_daemon_restart(
    make_app: Callable[..., FastAPI], app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    _close(tmux, pane, "missing")
    app.state.monitor.tick()
    again = _use(make_app(), table)
    again.state.monitor.tick()
    assert _state(again, sid) == "closed"
    del table.procs[AGENT]
    again.state.monitor.tick()
    assert _state(again, sid) in ("ended", "interrupted")


def test_a_pane_only_missed_is_its_terminal_again(app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    _close(tmux, pane, "missing")
    app.state.monitor.tick()
    tmux.panes[(SOCKET, pane.info.pane_id)] = pane
    assert app.state.monitor.tick().sessions_changed
    assert _state(app, sid) == "live" and app.state.sessions.get(sid).capabilities.screen


def test_nothing_goes_in_and_its_state_is_its_hooks(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    pane.screen = "Do you want to proceed?\n❯ 1. Yes\n  2. No\n"
    _close(tmux, pane, "dead")
    app.state.monitor.tick()
    headers = {"Authorization": f"Bearer {pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": sid}
    body = {"hook_event_name": "UserPromptSubmit", "prompt": "Go on"}
    assert client.post("/v1/hooks/claude-code", json=body, headers=headers).status_code == 200
    app.state.monitor.tick()
    shown = client.get(f"/v1/sessions/{sid}", headers=auth).json()
    assert (shown["terminal_closed"], shown["state"], shown["pending"], shown["tmux_pane"]) == (
        True,
        "busy",
        None,
        None,
    )
    can = shown["capabilities"]
    assert can["archive"] and not (can["screen"] or can["interrupt"] or can["images"] or can["fresh_start"])
    for path, sent in [("input", {"text": "hello", "enter": True}), ("approve", {"option": "1"}), ("deny", {})]:
        answer = client.post(f"/v1/sessions/{sid}/{path}", json=sent, headers=auth)
        assert answer.status_code == 409 and "still runs" in answer.json()["detail"], path
    assert client.get(f"/v1/sessions/{sid}/screen", headers=auth).status_code == 409
    assert pane.sent == []


def test_no_second_agent_on_its_conversation(app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    record = app.state.sessions.repo.get(sid)
    record.agent_id = CONVERSATION
    app.state.sessions.repo.upsert(record)
    _close(tmux, pane, "dead")
    app.state.monitor.tick()
    with pytest.raises(Conflict, match="still runs"):
        app.state.recovery.recover([sid])
    with pytest.raises(Conflict, match="still runs"):
        app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), resume=CONVERSATION))
    assert len(tmux.panes) == 1 and app.state.sessions.repo.get(sid).agent_process  # still told by an upsert after


@pytest.mark.parametrize("stubborn", [False, True])
@pytest.mark.parametrize("how", ["missing", "dead", "another server"])
def test_the_owner_archives_it_and_only_its_agent_is_stopped(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, table: Table, tmp_path: Path,
    how: str, stubborn: bool,
) -> None:  # fmt: skip
    if stubborn:
        table.stubborn = {AGENT}
    sid, pane = _start(app, tmux, tmp_path)
    assert app.state.sessions.runtimes["claude-code"].config.stop is None  # no `escalate`: signalled all the same
    _close(tmux, pane, how)
    app.state.monitor.tick()
    if how == "another server":  # its pane number is someone else's now
        other = tmux.add_pane(SOCKET, "work", "vim")
        tmux.panes[(SOCKET, pane.info.pane_id)] = tmux.panes.pop((SOCKET, other.info.pane_id))
        other.info = replace(other.info, pane_id=pane.info.pane_id)
    assert client.post(f"/v1/sessions/{sid}/archive", headers=auth).status_code == 204
    assert table.sent == [(AGENT, signal.SIGTERM), *([(AGENT, signal.SIGKILL)] if stubborn else [])]
    assert set(table.procs) == {PANE, SERVER}
    assert len(tmux.panes) == (1 if how == "another server" else 0)
    assert app.state.archiver.archive_store.record(sid) is not None and _state(app, sid) == "ended"


def test_a_pid_given_away_before_archiving_is_never_signalled(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, table: Table, tmp_path: Path
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    _close(tmux, pane, "missing")
    app.state.monitor.tick()
    table.procs[AGENT] = ("later", ("claude",), 1)
    assert client.post(f"/v1/sessions/{sid}/archive", headers=auth).status_code == 204
    assert table.sent == [] and AGENT in table.procs


@pytest.mark.parametrize("ticked", [True, False])
def test_an_agent_may_not_archive_it(app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path, ticked: bool) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    _close(tmux, pane, "missing")
    if ticked:  # else asked before muxtower saw the pane go: looked at then
        app.state.monitor.tick()
    with pytest.raises(Conflict, match="its agent still runs.*only the owner archives it"):
        app.state.mcp.session_tools.archive_session(ArchiveArgs(session_id=sid))
    with pytest.raises(Conflict, match="only the owner"):  # the hub passes on who asked
        api = NodeApi(app.state.directory, None, app.state.archiver, None, app.state.audit, None)  # type: ignore[arg-type]
        api.handle("archive", {"session_id": sid, "by_agent": True})
    assert table.sent == [] and app.state.archiver.archive_store.record(sid) is None
    assert app.state.sessions.repo.get(sid) is not None


def test_a_hub_says_an_agent_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[str, dict[str, object] | None]] = []
    source = object.__new__(NodeSource)
    monkeypatch.setattr(source, "_call", lambda _sid, method, params=None, timeout=0: asked.append((method, params)))
    source.archive_for_agent("box~s1")
    source.archive("box~s1")
    assert asked == [("archive", {"by_agent": True}), ("archive", None)]


def _talks(app: FastAPI, sid: str, conversation: str = CONVERSATION) -> None:
    record = app.state.sessions.repo.get(sid)
    record.agent_id = conversation
    app.state.sessions.repo.upsert(record)


@pytest.fixture
def transcript(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "claude"
    (home / "sessions").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    path = home / "projects" / "-w" / f"{CONVERSATION}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text('{"type":"user","message":{"role":"user","content":"hi"}}\n')
    return path


def test_its_conversation_gone_never_stops_the_archive(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, table: Table, tmp_path: Path
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    _talks(app, sid)  # known, and no file of it anywhere
    _close(tmux, pane, "missing")
    app.state.monitor.tick()
    assert client.get(f"/v1/sessions/{sid}/conversation", headers=auth).status_code == 503
    assert client.post(f"/v1/sessions/{sid}/archive", headers=auth).status_code == 204
    assert table.sent == [(AGENT, signal.SIGTERM)]
    assert app.state.archiver.archive_store.record(sid).items is None and _state(app, sid) == "ended"


def test_nor_an_interrupted_sessions(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, table: Table, tmp_path: Path
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    _talks(app, sid)
    table.procs = {}
    _close(tmux, pane, "another server")
    app.state.monitor.tick()
    assert _state(app, sid) == "interrupted"
    assert client.post(f"/v1/sessions/{sid}/archive", headers=auth).status_code == 204
    assert table.sent == [] and app.state.archiver.archive_store.record(sid) is not None


def test_an_interrupted_one_whose_agent_runs_after_all_is_stopped_too(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, table: Table, tmp_path: Path
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    kept = table.procs.pop(AGENT)
    _close(tmux, pane, "another server")
    app.state.monitor.tick()
    table.procs[AGENT] = kept  # it could not be read when it was looked at
    assert _state(app, sid) == "interrupted"
    assert client.post(f"/v1/sessions/{sid}/archive", headers=auth).status_code == 204
    assert table.sent == [(AGENT, signal.SIGTERM)]


def _both_refuse(app: FastAPI, sid: str, folder: Path) -> None:
    with pytest.raises(Conflict, match="still being stopped: try again"):
        app.state.recovery.resume(sid)
    with pytest.raises(Conflict, match="still being stopped: try again"):
        app.state.sessions.create(CreateSession(runtime="claude", cwd=str(folder), resume=CONVERSATION))
    # Continue in terminal asks this before it archives anything.
    assert "still being stopped" in app.state.sessions.preflight_resume("claude", str(folder), CONVERSATION)


@pytest.mark.parametrize("again", ["resume", "create"])
def test_nothing_starts_its_conversation_while_its_agent_is_being_stopped(
    transcript: Path, app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path, again: str
) -> None:
    waiting: list[Callable[[], None]] = []
    app.state.sessions.stopping = StopEscalation(table, sleep=lambda _: None, run=waiting.append)
    sid, pane = _start(app, tmux, tmp_path)
    _talks(app, sid)
    _close(tmux, pane, "missing")
    app.state.monitor.tick()
    app.state.archiver.archive(sid)
    _both_refuse(app, sid, tmp_path)
    assert not tmux.panes
    app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path)))  # any other is not held up
    table.stubborn = {AGENT}
    waiting.pop()()  # SIGTERM ignored, then SIGKILL
    assert table.sent == [(AGENT, signal.SIGTERM), (AGENT, signal.SIGKILL)]
    assert app.state.sessions.repo.endings() == ()
    if again == "resume":
        assert app.state.recovery.resume(sid).id == sid
    else:
        app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), resume=CONVERSATION))
    assert len(tmux.panes) == 2


def test_one_that_even_sigkill_does_not_end_yet_is_still_refused(
    transcript: Path, app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    _talks(app, sid)
    _close(tmux, pane, "missing")
    app.state.monitor.tick()
    monkeypatch.setattr(table, "signal_same", lambda *_: True)  # sent, and it hangs in the kernel
    app.state.archiver.archive(sid)
    _both_refuse(app, sid, tmp_path)
    del table.procs[AGENT]
    assert app.state.recovery.resume(sid).id == sid


def _start_again(app: FastAPI, sid: str, folder: Path, way: str) -> None:
    if way == "resume":
        app.state.recovery.resume(sid)
    else:
        app.state.sessions.create(CreateSession(runtime="claude", cwd=str(folder), resume=CONVERSATION))


@pytest.mark.parametrize("way", ["resume", "create"])
@pytest.mark.parametrize("failed", ["SIGTERM", "SIGKILL", "no thread"])
def test_a_start_tries_a_stop_that_failed_again(
    transcript: Path, app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    failed: str, way: str,
) -> None:  # fmt: skip
    sid, pane = _start(app, tmux, tmp_path)
    _talks(app, sid)
    _close(tmux, pane, "missing")
    app.state.monitor.tick()
    table.stubborn = {AGENT}
    with monkeypatch.context() as patched:
        send = table.signal_same

        def refused(pid: int, mark: str, sig: int) -> bool:
            if signal.Signals(sig).name == failed:
                raise PermissionError("not now")
            return send(pid, mark, sig)

        def no_thread(_: object) -> None:
            raise RuntimeError("can't start new thread")

        patched.setattr(table, "signal_same", refused)
        if failed == "no thread":
            patched.setattr(app.state.sessions.stopping, "run", no_thread)
        app.state.archiver.archive(sid)
    assert AGENT in table.procs and app.state.sessions.repo.endings()  # not stopped, and kept
    table.sent.clear()
    _start_again(app, sid, tmp_path, way)
    assert table.sent == [(AGENT, signal.SIGTERM), (AGENT, signal.SIGKILL)]  # once
    assert len(tmux.panes) == 1 and app.state.sessions.repo.endings() == ()


def test_a_refused_start_never_signals_a_pid_given_away(
    transcript: Path, app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    waiting: list[Callable[[], None]] = []
    app.state.sessions.stopping = StopEscalation(table, sleep=lambda _: None, run=waiting.append)
    sid, pane = _start(app, tmux, tmp_path)
    _talks(app, sid)
    _close(tmux, pane, "missing")
    app.state.monitor.tick()
    app.state.archiver.archive(sid)
    with monkeypatch.context() as patched:
        patched.setattr(table, "signal_same", lambda *_: 1 / 0)
        waiting.pop()()
    _both_refuse(app, sid, tmp_path)
    assert len(waiting) == 1  # refused three times, and one stop under way
    table.procs[AGENT] = ("later", ("claude",), 1)  # after the refusal looked, before the signal
    waiting.pop()()
    assert table.sent == [] and app.state.sessions.repo.endings() == ()
    app.state.recovery.resume(sid)  # nor by a start that finds it given away
    assert table.sent == [] and waiting == []


@pytest.mark.parametrize("meanwhile", ["still runs", "ended", "pid given away"])
def test_a_daemon_restarted_meanwhile_finishes_the_stop(
    transcript: Path, make_app: Callable[..., FastAPI], app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path,
    meanwhile: str,
) -> None:  # fmt: skip
    app.state.sessions.stopping = StopEscalation(table, sleep=lambda _: None, run=lambda _: None)  # never got to it
    sid, pane = _start(app, tmux, tmp_path)
    _talks(app, sid)
    _close(tmux, pane, "missing")
    app.state.monitor.tick()
    app.state.archiver.archive(sid)
    if meanwhile == "ended":
        del table.procs[AGENT]
    elif meanwhile == "pid given away":
        table.procs[AGENT] = ("later", ("claude",), 1)
    else:
        table.stubborn = {AGENT}
    again = _use(make_app(), table)
    if meanwhile == "still runs":
        again.state.sessions.stopping = StopEscalation(table, sleep=lambda _: None, run=lambda _: None)
        _both_refuse(again, sid, tmp_path)
        _use(again, table)
    with TestClient(again):  # the daemon starts
        pass
    ran = meanwhile == "still runs"
    assert table.sent == ([(AGENT, signal.SIGTERM), (AGENT, signal.SIGKILL)] if ran else [])
    assert again.state.sessions.repo.endings() == ()
    assert again.state.recovery.resume(sid).id == sid


def _waits(app: FastAPI, table: Table, on_grace: Callable[[], None] = lambda: None) -> list[str]:
    """What happens after an archive, in order: each grace waited out (`on_grace` runs in the first) and signal."""
    told: list[str] = []
    send = table.signal_same

    def sleep(_: float) -> None:
        told.append("wait")
        if told == ["wait"]:
            on_grace()

    def signal_same(pid: int, mark: str, sig: int) -> bool:
        if sent := send(pid, mark, sig):
            told.append(f"{signal.Signals(sig).name} {pid}")
        return sent

    table.signal_same = signal_same  # type: ignore[method-assign]
    app.state.sessions.stopping = StopEscalation(table, sleep=sleep, run=lambda work: work())
    return told


@pytest.mark.parametrize("stubborn", [False, True])
def test_a_normal_archive_ends_an_agent_that_ignores_the_hangup(
    app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path, stubborn: bool
) -> None:
    sid, _ = _start(app, tmux, tmp_path)
    table.stubborn = {AGENT} if stubborn else set()
    told = _waits(app, table)
    assert app.state.archiver.archive(sid) and not tmux.panes
    assert told[:3] == ["wait", f"SIGTERM {AGENT}", "wait"]  # the hangup has its grace first
    assert told[3:4] == ([f"SIGKILL {AGENT}"] if stubborn else [])
    assert {PANE, SERVER} <= set(table.procs) and AGENT not in table.procs  # what it started is not the agent
    assert _state(app, sid) == "ended" and app.state.sessions.repo.endings() == ()


@pytest.mark.parametrize("meanwhile", ["ended", "pid given away"])
def test_one_the_hangup_ended_is_never_signalled(
    transcript: Path, app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path, meanwhile: str
) -> None:
    sid, _ = _start(app, tmux, tmp_path)
    _talks(app, sid)

    def hung_up() -> None:
        del table.procs[AGENT]
        if meanwhile == "pid given away":
            table.procs[AGENT] = ("later", ("claude",), 1)

    told = _waits(app, table, hung_up)
    app.state.archiver.archive(sid)
    assert told == ["wait"] and table.sent == [] and app.state.sessions.repo.endings() == ()
    assert app.state.recovery.resume(sid).id == sid


def test_one_archived_before_the_first_look_is_found_as_its_pane_closes(
    app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path
) -> None:
    made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path)))
    pane = next(iter(tmux.panes.values()))
    pane.info = replace(pane.info, pid=PANE)
    assert app.state.sessions.repo.get(made.id).agent_process is None
    app.state.archiver.archive(made.id)
    assert table.sent == [(AGENT, signal.SIGTERM)]


@pytest.mark.parametrize("runs", [True, False], ids=["its agent", "only its shell"])
def test_archiving_an_adopted_pane_ends_its_agent_never_its_shell(
    app: FastAPI, tmux: FakeTmux, table: Table, runs: bool
) -> None:
    pane = tmux.add_pane("default", "work", "claude")
    pane.info = replace(pane.info, pid=PANE)
    if not runs:
        del table.procs[AGENT]
    app.state.monitor.tick()
    [record] = app.state.sessions.repo.list()
    app.state.archiver.archive(record.id)
    assert table.sent == ([(AGENT, signal.SIGTERM)] if runs else []) and PANE in table.procs


def test_nothing_starts_its_conversation_within_the_hangups_grace_and_a_restart_finishes(
    transcript: Path, make_app: Callable[..., FastAPI], app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path
) -> None:
    sid, _ = _start(app, tmux, tmp_path)
    _talks(app, sid)
    waiting: list[Callable[[], None]] = []
    app.state.sessions.stopping = StopEscalation(table, sleep=lambda _: None, run=waiting.append)
    app.state.archiver.archive(sid)
    _both_refuse(app, sid, tmp_path)
    assert table.sent == [] and len(waiting) == 1  # a refused start does not cut the grace short
    again = _use(make_app(), table)  # the daemon stopped within it
    with TestClient(again):
        pass
    assert table.sent == [(AGENT, signal.SIGTERM)] and again.state.sessions.repo.endings() == ()
    assert again.state.recovery.resume(sid).id == sid


@pytest.mark.parametrize("way", ["resume", "create"])
@pytest.mark.parametrize(("ends_after", "starts"), [(0.5, True), (1.95, True), (2.5, False)])
def test_a_start_right_after_an_archive_waits_a_moment_for_the_agent_to_go(
    transcript: Path, app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, table: Table,
    tmp_path: Path, ends_after: float, starts: bool, way: str,
) -> None:  # fmt: skip
    sid, _ = _start(app, tmux, tmp_path)
    _talks(app, sid)
    app.state.sessions.stopping = StopEscalation(table, sleep=lambda _: None, run=lambda _: None)  # in its grace
    app.state.archiver.archive(sid)
    began = table.now
    table.ends_at[AGENT] = began + ends_after  # on the hangup
    if way == "resume":
        said = client.post(f"/v1/sessions/{sid}/resume", headers=auth)
    else:
        body = {"runtime": "claude", "cwd": str(tmp_path), "resume": CONVERSATION}
        said = client.post("/v1/sessions", json=body, headers=auth)
    assert table.now - began <= 2.0 + 1e-6 and table.sent == []
    if starts:
        assert said.is_success and len(tmux.panes) == 1 and ends_after <= table.now - began < ends_after + 0.11
    else:
        assert said.status_code == 409 and "still being stopped: try again" in said.text and not tmux.panes


def test_a_start_with_no_agent_to_wait_for_does_not_wait(
    transcript: Path, app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path
) -> None:
    sid, _ = _start(app, tmux, tmp_path)
    _talks(app, sid)
    app.state.archiver.archive(sid)
    began = table.now
    assert app.state.recovery.resume(sid).id == sid and table.now == began


def test_a_pane_that_will_not_close_keeps_its_agent(
    app: FastAPI, tmux: FakeTmux, table: Table, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, _ = _start(app, tmux, tmp_path)

    def refuse(socket: str, name: str) -> None:
        raise OSError("tmux did not answer")

    monkeypatch.setattr(tmux, "kill_session", refuse)
    with pytest.raises(OSError):
        app.state.archiver.archive(sid)
    assert _state(app, sid) == "live" and table.sent == [] and app.state.sessions.repo.endings() == ()


def _number_taken(tmux: FakeTmux, pane: FakePane, monkeypatch: pytest.MonkeyPatch, screen: str = "") -> FakePane:
    """Another session's pane has its number now: reading it, or typing into it, fails the test. It
    runs a shell: an agent's would be adopted, and rightly read as its own."""
    other = tmux.add_pane(SOCKET, "work", "zsh")
    other.screen = screen
    del tmux.panes[(SOCKET, other.info.pane_id)]
    tmux.panes[(SOCKET, pane.info.pane_id)] = other

    def never(*_: object, **__: object) -> None:
        pytest.fail("its pane is not its own any more")

    for read in ("capture", "capture_sized", "capture_box", "send_key", "send_text", "paste"):
        monkeypatch.setattr(tmux, read, never)
    return other


def _hold(app: FastAPI, sid: str, *, first: bool, automatic: bool = False) -> dict[str, HeldInput]:
    kept = {"h1": HeldInput(HeldMessage(text="hello", enter=True), automatic, first=first)}
    app.state.directory._held[sid] = dict(kept)
    return kept


@pytest.mark.parametrize(
    "way", ["suggestion", "send now", "unsent", "message", "a teammate's", "held", "held, the first", "held, sent"]
)
def test_nothing_is_read_from_or_typed_into_the_pane_that_has_its_number_now(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, way: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    _close(tmux, pane, "another server")
    app.state.monitor.tick()
    _number_taken(tmux, pane, monkeypatch)
    directory = app.state.directory
    kept = _hold(app, sid, first="first" in way)
    with pytest.raises(Conflict, match="still runs"):
        if way == "suggestion":
            directory.accept_suggestion(sid, "Go on")
        elif way == "send now":
            directory.send_now(sid)
        elif way == "unsent":
            directory.resolve_unsent(sid, "u1", send=True)
        elif way == "a teammate's":
            directory.send_if_no_dialog(sid, SendInput(text="hello", enter=True))
        elif way == "held, sent":
            directory.send_held(sid, "h1")
        elif way.startswith("held"):
            directory.resolve_held(sid, "h1", type_now=True)
        else:
            directory.send_or_hold(sid, SendInput(text="hello", enter=True))
    assert directory._held[sid] == kept


def test_looks_in_the_background_leave_the_pane_that_has_its_number_now(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    _close(tmux, pane, "another server")
    app.state.monitor.tick()
    _number_taken(tmux, pane, monkeypatch)
    directory = app.state.directory
    for first in (False, True):
        kept = _hold(app, sid, first=first, automatic=True)
        directory._observe_held_login(sid)
        assert sid not in directory._held_login
        if first:
            directory._deliver_first(directory.get(sid), "h1")
            assert not directory._ready_for_first(sid)
        assert directory._held[sid] == kept


@pytest.mark.parametrize("first", [False, True])
def test_a_held_message_stays_when_the_terminal_closes_after_the_look_at_it(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: bool
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    _close(tmux, pane, "another server")
    app.state.monitor.tick()
    _number_taken(tmux, pane, monkeypatch)
    directory = app.state.directory
    kept = _hold(app, sid, first=first)
    shown = Classification(AgentState.IDLE if first else AgentState.NEEDS_PERMISSION, None)
    monkeypatch.setattr(directory, "_input_screen", lambda *_, **__: shown)  # as read just before
    with pytest.raises(AgentEnded):
        directory.resolve_held(sid, "h1", type_now=True)
    assert directory._held[sid] == kept


def test_enter_is_not_pressed_again_in_the_pane_that_has_its_number_now(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sid, pane = _start(app, tmux, tmp_path)
    submits, clock = app.state.terminal.submits, Clock()
    submits.clock = clock
    pane.screen = box("")
    mark = submits.mark()
    app.state.directory.send_input(sid, SendInput(text=ASCII, enter=True))
    _close(tmux, pane, "another server")
    other = _number_taken(tmux, pane, monkeypatch, box(ASCII))  # the very same words wait there
    for _ in range(12):
        clock.now += 2
        app.state.monitor.tick()
    assert _state(app, sid) == "closed" and other.sent == []
    assert submits.unsent(sid) is None and sid not in submits._typed
    assert submits.outcome(sid, mark, 0) is None  # not known to have gone, nor to have stayed


class _Remote:
    """Remote Control, or a node: what was asked of it, and what it answers."""

    def __init__(self, name: str, asked: list[str], refuses: Exception | None = None) -> None:
        self.name, self.asked, self.refuses = name, asked, refuses

    def archive(self, session_id: str) -> None:
        self.asked.append(f"{self.name} {session_id}")
        if self.refuses:
            raise self.refuses


class _Node(_Remote):
    def archive_for_agent(self, session_id: str) -> None:
        self.asked.append("for an agent")
        self.archive(session_id)


@pytest.mark.parametrize("case", ["agent refused", "agent", "agent, remote fails", "owner", "owner, remote fails"])
def test_a_nodes_session_is_asked_of_its_node_first_for_an_agent(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    sid, _ = _start(app, tmux, tmp_path)
    view = app.state.sessions.get(sid).model_copy(update={"id": "box~s1", "remote_id": "cse_1", "node": "box"})
    asked: list[str] = []
    node = _Node("node", asked, Conflict("only the owner") if case == "agent refused" else None)
    remote = _Remote("remote", asked, Unavailable("down") if "fails" in case else None)
    directory = app.state.directory
    monkeypatch.setattr(directory, "get", lambda _sid: view)
    monkeypatch.setattr(directory, "source_of", {"box~s1": node, "cse_1": remote}.get)
    monkeypatch.setattr(app.state.archiver, "_history", lambda *_, **__: (None, []))
    kept = lambda: app.state.archiver.archive_store.record("box~s1") is not None  # noqa: E731
    if case in ("agent refused", "owner, remote fails"):
        with pytest.raises((Conflict, Unavailable)):
            app.state.archiver.archive("box~s1", by_agent=case == "agent refused")
        assert not kept()  # nothing changed: Remote Control not asked, or the node not
        assert asked == (["for an agent", "node box~s1"] if case == "agent refused" else ["remote cse_1"])
        return
    app.state.archiver.archive("box~s1", by_agent=case != "owner")
    assert kept()
    in_order = ["remote cse_1", "node box~s1"] if case == "owner" else ["for an agent", "node box~s1", "remote cse_1"]
    assert asked == in_order


# --- real processes of this test's own ----------------------------------------------------------------------------


def _child(code: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)  # noqa: S603


def test_a_mark_is_one_processs_and_an_exited_one_has_none() -> None:
    child = _child("import time; print(flush=True); time.sleep(60)")
    try:
        assert child.stdout and child.stdout.readline()
        mark = procfs.process_mark(child.pid)
        assert mark and mark == procfs.process_mark(child.pid) != procfs.process_mark(os.getpid())
        os.kill(child.pid, signal.SIGKILL)
        os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)  # ended, not collected: a zombie
        assert procfs.alive(child.pid) and procfs.process_mark(child.pid) is None
    finally:
        child.kill()
        child.wait()
    assert procfs.process_mark(child.pid) is None


def test_a_real_signal_goes_only_to_the_same_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("muxtower.infra.reaper.process_mark", procfs.process_mark)
    child = _child("import time; print(flush=True); time.sleep(60)")
    try:
        assert child.stdout and child.stdout.readline()
        reaper, mark = ProcfsReaper(), procfs.process_mark(child.pid)
        assert mark and not reaper.signal_same(child.pid, mark + "0", signal.SIGTERM)
        assert child.poll() is None
        assert reaper.signal_same(child.pid, mark, signal.SIGTERM)
        assert child.wait(10) == -signal.SIGTERM
        assert not reaper.signal_same(child.pid, mark, signal.SIGTERM)
    finally:
        child.kill()
        child.wait()
