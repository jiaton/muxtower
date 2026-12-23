"""A runtime with `[stop] escalate` has what its closed pane left running sent SIGTERM, then SIGKILL, by
pid, each checked to be the same process; one without it has only its agent ended (`test_terminal_closed.py`)."""

import dataclasses
import logging
import signal
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict
from muxtower.runtimes.spec import StopConfig, load_runtimes
from muxtower.sessions.left_running import LeftRunning
from muxtower.sessions.models import CreateSession
from muxtower.sessions.stopping import KILLED_SECONDS, StopEscalation
from muxtower.terminal.ports import Proc
from tests.fakes import FakeTmux

PANE_PID, CHILD_PID = 4242, 4243
CONVERSATION = "11111111-2222-4333-8444-555555555555"


class FakeReaper:
    """A process table: `ignores` survives SIGTERM and goes on SIGKILL; `hangup` ends while the pane closes;
    `term` ends on SIGTERM. `reused` pids are given to another process during the grace."""

    def __init__(
        self, kinds: dict[int, str], reused: frozenset[int] = frozenset(),
        names: dict[int, tuple[str, ...]] | None = None, parents: dict[int, int] | None = None,
    ) -> None:  # fmt: skip
        self.table = {pid: (1000.0 + pid, kind) for pid, kind in kinds.items()}
        # what each runs as (by default the runtime's binary: the agent), and its parent (by default the pane)
        self.names = {pid: (names or {}).get(pid, ("claude",)) for pid in kinds}
        self.parents = {pid: (parents or {}).get(pid, 0 if pid == PANE_PID else PANE_PID) for pid in kinds}
        self.reused = reused
        self.sent: list[tuple[int, int]] = []
        self.on_signal: Callable[[], None] = lambda: None
        self.sleeps = 0

    def family(self, pid: int) -> list[Proc]:
        return [Proc(p, started, self.parents[p], self.names[p]) for p, (started, _) in self.table.items()]

    def mark(self, pid: int) -> str | None:
        return str(self.table[pid][0]) if pid in self.table else None

    def signal_same(self, pid: int, mark: str, sig: int) -> bool:
        if self.mark(pid) != mark:
            return False
        self.on_signal()
        self.sent.append((pid, sig))
        kind = self.table[pid][1]
        if sig == signal.SIGKILL or kind == "term":
            del self.table[pid]
        return True

    def sleep(self, seconds: float) -> None:
        if seconds == KILLED_SECONDS:
            return
        assert seconds == 2
        self.sleeps += 1
        if self.sleeps == 1:  # the grace after the hangup
            for pid, (started, kind) in list(self.table.items()):
                if kind == "hangup":
                    del self.table[pid]
                elif pid in self.reused:
                    self.table[pid] = (started + 50, kind)


def _escalating(app: FastAPI, reaper: FakeReaper, escalate: bool = True) -> None:
    now = [100.0]

    def wait(seconds: float) -> None:
        now[0] += seconds

    runtime = app.state.sessions.runtimes["claude-code"]
    runtime.config = runtime.config.model_copy(update={"stop": StopConfig(grace_seconds=2, escalate=escalate)})
    app.state.sessions.stopping = StopEscalation(reaper, sleep=reaper.sleep, run=lambda work: work())
    app.state.sessions.left = LeftRunning(app.state.sessions.repo, reaper, clock=lambda: now[0], sleep=wait)


def _start(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> str:
    made = app.state.sessions.create(CreateSession(runtime="claude", cwd=str(tmp_path), name="Plan the launch"))
    pane = next(p for p in tmux.panes.values() if p.info.session_name == made.tmux_session)
    pane.info = dataclasses.replace(pane.info, pid=PANE_PID)
    return str(made.id)


def test_an_agent_that_ignores_sigterm_gets_sigkill_and_a_log_line(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "ignores", CHILD_PID: "term"})
    _escalating(app, reaper)
    sid = _start(app, tmux, tmp_path)
    with caplog.at_level(logging.INFO, logger="muxtower.sessions"):
        app.state.sessions.terminate(sid)
    assert reaper.sent == [
        (PANE_PID, signal.SIGTERM), (CHILD_PID, signal.SIGTERM), (PANE_PID, signal.SIGKILL),
    ]  # fmt: skip
    told = [r.getMessage() for r in caplog.records if "sent SIGTERM" in r.getMessage()]
    assert told == [
        f"session {sid}: archived, its agent ignored the hangup: claude-code pid {PANE_PID} sent SIGTERM, then SIGKILL",
        f"session {sid}: archived, its agent ignored the hangup: claude-code pid {CHILD_PID} sent SIGTERM",
    ]


def test_processes_that_end_on_the_hangup_are_never_signalled(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "hangup", CHILD_PID: "hangup"})
    _escalating(app, reaper)
    app.state.sessions.terminate(_start(app, tmux, tmp_path))
    assert reaper.sent == [] and reaper.sleeps == 1


def test_a_pid_given_to_another_process_is_left_alone(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "hangup", CHILD_PID: "ignores"}, reused=frozenset({CHILD_PID}))
    _escalating(app, reaper)
    app.state.sessions.terminate(_start(app, tmux, tmp_path))
    assert reaper.sent == []


def test_without_escalate_only_the_agent_itself_is_signalled(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "ignores", CHILD_PID: "ignores"}, names={PANE_PID: ("node",)})  # a wrapper
    _escalating(app, reaper, escalate=False)
    app.state.sessions.terminate(_start(app, tmux, tmp_path))
    assert reaper.sent == [(CHILD_PID, signal.SIGTERM), (CHILD_PID, signal.SIGKILL)]


def test_the_archive_record_is_written_before_the_pane_closes_or_any_signal(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "ignores"})
    _escalating(app, reaper)
    sid = _start(app, tmux, tmp_path)
    store = app.state.archiver.archive_store
    seen: list[str] = []
    real_kill = tmux.kill_session

    def kill_session(socket: str, name: str) -> None:
        seen.append("kept" if store.get(sid) else "not kept")
        real_kill(socket, name)

    tmux.kill_session = kill_session  # type: ignore[method-assign]
    reaper.on_signal = lambda: seen.append("kept" if store.get(sid) else "not kept")
    assert app.state.archiver.archive(sid)
    assert seen == ["kept", "kept", "kept"] and reaper.sent[-1] == (PANE_PID, signal.SIGKILL)


def test_a_pane_that_will_not_close_leaves_its_session_unarchived(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app()
    sid = _start(app, tmux, tmp_path)

    def refuse(socket: str, name: str) -> None:
        raise OSError("tmux did not answer")

    tmux.kill_session = refuse  # type: ignore[method-assign]
    with pytest.raises(OSError):
        app.state.archiver.archive(sid)
    assert app.state.archiver.archive_store.get(sid) is None and app.state.sessions.repo.get(sid)


def test_only_opencode_escalates_of_the_shipped_runtimes_and_a_bad_stop_turns_it_off(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    escalating = {name for name, rt in load_runtimes(None).items() if rt.config.stop and rt.config.stop.escalate}
    assert escalating == {"opencode"}  # Claude Code and Codex: only the agent itself is ended
    (tmp_path / "shell.toml").write_text(
        'name = "shell"\nbinary = "sh"\n[stop]\ngrace_seconds = 600\nescalate = true\n'
    )
    loaded = load_runtimes(tmp_path)
    assert loaded["shell"].config.stop is None and "ignoring [stop] in runtime file shell.toml" in caplog.text


def test_when_the_entry_cannot_be_taken_back_either_the_close_error_is_raised_and_logged(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = make_app()
    sid = _start(app, tmux, tmp_path)

    def refuse(socket: str, name: str) -> None:
        raise OSError("tmux did not answer")

    def broken(session_id: str) -> None:
        raise RuntimeError("database is locked")

    tmux.kill_session = refuse  # type: ignore[method-assign]
    app.state.archiver.archive_store.delete = broken
    with pytest.raises(OSError, match="tmux did not answer"):  # the close's error, not the delete's
        app.state.archiver.archive(sid)
    assert f"session {sid}: its pane did not close, and its archived entry stays" in caplog.text
    assert app.state.sessions.repo.get(sid)  # still live


def test_only_the_agent_is_ended_never_what_it_started_to_outlive_it(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    """The pane runs a wrapper (node) that runs the agent (`claude`), which started `nohup ./server &`: the
    server is the owner's, and goes on; the agent and the wrapper between it and the pane end."""
    app = make_app()
    agent, server = CHILD_PID, CHILD_PID + 1
    reaper = FakeReaper(
        {PANE_PID: "ignores", agent: "ignores", server: "ignores"},
        names={PANE_PID: ("node",), server: ("server", "nohup")},
        parents={server: agent},
    )
    _escalating(app, reaper)
    app.state.sessions.terminate(_start(app, tmux, tmp_path))
    signalled = {pid for pid, _ in reaper.sent}
    assert signalled == {PANE_PID, agent} and server in reaper.table


def test_where_nothing_runs_as_its_binary_only_what_muxtower_started_in_the_pane_is_ended(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    app = make_app()
    reaper = FakeReaper({PANE_PID: "ignores", CHILD_PID: "ignores"}, names={PANE_PID: ("bash",), CHILD_PID: ("vim",)})
    _escalating(app, reaper)
    sid = _start(app, tmux, tmp_path)
    with caplog.at_level(logging.INFO, logger="muxtower.sessions"):
        app.state.sessions.terminate(sid)
    assert reaper.sent == [(PANE_PID, signal.SIGTERM), (PANE_PID, signal.SIGKILL)]
    said = [r.getMessage() for r in caplog.records if "no process runs as" in r.getMessage()]
    assert said == [f"session {sid}: no process runs as claude (2 in its pane)"]  # no argv


def test_the_agent_is_found_by_its_executable_or_its_argv0() -> None:
    from muxtower.sessions.stopping import agent_of

    family = [
        Proc(1, 1.0, 0, ("bash",)),
        Proc(2, 2.0, 1, ("node",)),  # a wrapper: kept, as the agent's ancestor in the pane
        Proc(3, 3.0, 2, (".opencode-real", "opencode")),  # argv[0] says it
        Proc(4, 4.0, 3, ("rg",)),  # a tool it started: not the agent's
    ]
    assert [p.pid for p in agent_of(family, "/usr/local/bin/opencode")] == [1, 2, 3]
    assert agent_of(family, "claude") == []


@pytest.mark.parametrize("meanwhile", ["still run", "agent gone", "ended", "pids given away"])
def test_a_daemon_restarted_within_the_grace_finishes_the_stop(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, meanwhile: str
) -> None:
    """Every process it recorded, the wrapper too; its conversation is held back until all are gone."""
    app = make_app()
    server = CHILD_PID + 1
    reaper = FakeReaper(
        {PANE_PID: "ignores", CHILD_PID: "ignores", server: "ignores"},
        names={PANE_PID: ("node",), server: ("server",)},
        parents={server: CHILD_PID},
    )
    _escalating(app, reaper)
    asked: list[Callable[[], None]] = []
    app.state.sessions.stopping = StopEscalation(reaper, sleep=reaper.sleep, run=asked.append)
    sid = _start(app, tmux, tmp_path)
    record = app.state.sessions.repo.get(sid)
    record.agent_id = CONVERSATION
    app.state.sessions.repo.upsert(record)
    app.state.archiver.archive(sid)
    assert len(asked) == 1 and reaper.sent == []  # and the daemon stops here, within the grace
    if meanwhile == "agent gone":
        del reaper.table[CHILD_PID]
    elif meanwhile == "ended":
        del reaper.table[PANE_PID], reaper.table[CHILD_PID]
    elif meanwhile == "pids given away":
        for pid in (PANE_PID, CHILD_PID):
            reaper.table[pid] = (9.0, "ignores")

    again = make_app()
    _escalating(again, reaper)
    left = {"still run": [PANE_PID, CHILD_PID], "agent gone": [PANE_PID]}.get(meanwhile, [])
    if left:
        with _never_run(again, reaper), pytest.raises(Conflict, match="still being stopped"):
            again.state.sessions.one_agent("claude-code", None, {CONVERSATION})
    with TestClient(again):  # the daemon starts
        pass
    assert reaper.sent == [(p, signal.SIGTERM) for p in left] + [(p, signal.SIGKILL) for p in left]
    assert server in reaper.table and again.state.sessions.repo.endings() == ()
    again.state.sessions.one_agent("claude-code", None, {CONVERSATION})  # free again


@contextmanager
def _never_run(app: FastAPI, reaper: FakeReaper) -> Iterator[None]:
    """A refused start asks for the stop again: here it never gets to run, so only the restart can finish it."""
    kept = app.state.sessions.stopping
    app.state.sessions.stopping = StopEscalation(reaper, sleep=reaper.sleep, run=lambda _: None)
    yield
    app.state.sessions.stopping = kept


def test_one_kept_by_an_earlier_version_is_still_read() -> None:
    from muxtower.sessions.left_running import AgentProcess, dump_all, load_all

    one = AgentProcess(5001, "boot:12")
    assert load_all(one.dump()) == [one] and load_all(dump_all([one, one])) == [one, one]
    assert load_all("not json") == load_all("null") == load_all('[{"pid": 1}]') == []
