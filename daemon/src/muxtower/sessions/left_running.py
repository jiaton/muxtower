"""An agent can outlive its terminal: a pane closed under it (`kill-pane`, a tmux server that went) hangs up, and a
program may ignore that; tmux 3.4 also calls a pane dead whose program only let go of the terminal. Its session is not
over then, and one started again beside it would write to the same conversation.

So while a pane is there, the process its agent runs as is noted (`note`, kept with the session: a daemon restart must
not forget it), and a session whose pane is gone is settled only once that same process is (`runs`, asked at every tick:
one read of `/proc`, never a timer). The agent is what of the pane's processes runs as the runtime's declared `binary`;
in a pane muxtower started where none does (a script, `node`), the pane's own process, which muxtower started as the
agent. In an adopted pane where none does, nothing is noted: its shell is not the agent. Nor is what an agent started
(a server meant to outlive it).

Archiving stops that process: at once where the terminal had closed before (the owner's to ask), else (the archive
closes the pane itself) once the hangup had its grace, then with what runs it there when its runtime escalates
(`stopping.py`). It can take that long to go, so it is kept (`ending_agents`) until it is gone: nothing starts its
conversation again before (`SessionService.one_agent`: a start waits for it a moment, `GONE_WITHIN_SECONDS`, as most
end on the hangup, then is refused), and a start that finds it, or a daemon restarted meanwhile, tries the stop again
if it is not under way."""

import json
import os
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from muxtower.infra import procfs
from muxtower.sessions.ports import EndingAgent, SessionRecord, SessionRepository, SessionSource
from muxtower.terminal.ports import PaneInfo, ProcessReaper

STILL_RUNS = "its agent still runs, though its terminal is closed"
OWNER_ARCHIVES = f"{STILL_RUNS}: only the owner archives it, which stops the agent"
STILL_STOPPING = "its agent is still being stopped: try again in a few seconds"
LOOK_AGAIN_SECONDS = 10.0  # between two looks through a pane's processes for its agent
GONE_WITHIN_SECONDS = 2.0  # a start waits so long for an agent being stopped
GONE_LOOK_SECONDS = 0.1  # between two looks whether it is gone


@dataclass(frozen=True)
class AgentProcess:
    """A process, told from a later one given its pid by `mark` (`procfs.process_mark`)."""

    pid: int
    mark: str

    def dump(self) -> str:
        return json.dumps({"pid": self.pid, "mark": self.mark})

    @classmethod
    def load(cls, raw: str | None) -> "AgentProcess | None":
        try:
            kept = json.loads(raw) if raw else {}
            return cls(int(kept["pid"]), str(kept["mark"]))
        except (ValueError, TypeError, KeyError):
            return None


def dump_all(processes: Sequence[AgentProcess]) -> str:
    """As `EndingAgent.process` keeps them."""
    return json.dumps([{"pid": p.pid, "mark": p.mark} for p in processes])


def load_all(raw: str) -> list[AgentProcess]:
    """None of what cannot be read. A single one, not in a list, is as an earlier version kept it."""
    try:
        kept = json.loads(raw)
        return [AgentProcess(int(p["pid"]), str(p["mark"])) for p in (kept if isinstance(kept, list) else [kept])]
    except (ValueError, TypeError, KeyError):
        return []


@dataclass
class _Look:
    pane_pid: int
    at: float
    sure: bool  # a process that runs as the runtime's binary, not the pane's own taken for it


class LeftRunning:
    def __init__(
        self,
        repo: SessionRepository,
        reaper: ProcessReaper,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.repo, self.reaper, self.clock, self.sleep = repo, reaper, clock, sleep
        self._looks: dict[str, _Look] = {}

    def note(self, record: SessionRecord, pane: PaneInfo, binary: str) -> None:
        """Blocking. The session's pane is there: its agent's process kept, looked for once per pane, and again (at
        most every `LOOK_AGAIN_SECONDS`) once that process went, or while it is only the pane's own."""
        if pane.pid <= 1:
            return
        look, now = self._looks.get(record.id), self.clock()
        if look is not None and look.pane_pid == pane.pid:
            if (look.sure and self.runs(record)) or now - look.at < LOOK_AGAIN_SECONDS:
                return
        name = os.path.basename(binary)
        running = (p for p in self.reaper.family(pane.pid) if p.pid not in procfs.OWN_FORKS)
        found = next((p.pid for p in running if name and name in p.names), None)
        self._looks[record.id] = _Look(pane.pid, now, found is not None)
        pid = found or (pane.pid if record.source == SessionSource.LAUNCHED else None)
        mark = self.reaper.mark(pid) if pid else None
        kept = AgentProcess(pid, mark).dump() if pid and mark else None
        if kept != record.agent_process:
            record.agent_process = kept
            self.repo.note_agent_process(record.id, kept)

    def runs(self, record: SessionRecord) -> AgentProcess | None:
        """Blocking. The agent's process while it still runs, the same one; None once it ended, or when it was never
        seen or cannot be told."""
        process = AgentProcess.load(record.agent_process)
        return process if process and self._same(process) else None

    def _same(self, process: AgentProcess) -> bool:
        return self.reaper.mark(process.pid) == process.mark

    def endings(self) -> list[tuple[EndingAgent, list[AgentProcess]]]:
        """Blocking. The agents being stopped (`SessionService._keep_ending`), each with those of its processes that
        still run; one with none left is dropped."""
        found = []
        for ending in self.repo.endings():
            if left := [p for p in load_all(ending.process) if self._same(p)]:
                found.append((ending, left))
            else:
                self.repo.drop_ending(ending.session_id, ending.process)
        return found

    def soon(self, gone: Callable[[], bool]) -> bool:
        """Blocking. Whether `gone` comes true within `GONE_WITHIN_SECONDS`, looked at until then."""
        until = self.clock() + GONE_WITHIN_SECONDS
        while not gone():
            if (rest := until - self.clock()) <= 0:
                return False
            self.sleep(min(GONE_LOOK_SECONDS, rest))
        return True

    def forget(self, session_id: str) -> None:
        self._looks.pop(session_id, None)
