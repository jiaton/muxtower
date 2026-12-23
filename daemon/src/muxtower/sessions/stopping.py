"""An agent that ignores tmux's hangup keeps running when muxtower closes its pane, holding its port, its
files and its memory. So what an archived session's agent runs as, read before the pane closes, is sent SIGTERM
`[stop] grace_seconds` after it closed, and SIGKILL `grace_seconds` later, in the background. That is the one process
noted (`left_running.py`), or, for a runtime that says so (`[stop] escalate`), each of the pane's processes that runs
as the runtime's declared `binary` (its executable's or its argv[0]'s name), with the processes between it and the
pane. Never what the agent started, which may be meant to outlive it (`nohup ./server &`), and nothing at all when no
process can be told to be the agent. Only those, by pid, each checked to be the same one (its mark): a pid given
since to another process is left alone. What a session keeps (archive = end + keep) is written before its pane
closes: this changes how surely it ends, never what is kept.

The waits and signals run in a daemon thread each. A daemon stopped or restarted within the grace sends none of them:
the caller keeps the processes (`ending_agents`) until they are gone, and asks again as it starts."""

import logging
import os
import signal
import threading
import time
from collections.abc import Callable, Sequence

from muxtower.sessions.left_running import AgentProcess
from muxtower.terminal.ports import Proc, ProcessReaper

logger = logging.getLogger("muxtower.sessions")

KILLED_SECONDS = 0.5  # for a process sent SIGKILL to be gone


def in_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="stop-escalation", daemon=True).start()


def agent_of(family: list[Proc], binary: str) -> list[Proc]:
    """Of a pane's processes (parents first), those that run as `binary` and their ancestors among them."""
    name = os.path.basename(binary)
    by_pid = {proc.pid: proc for proc in family}
    kept: dict[int, Proc] = {}
    for proc in family:
        if name and name in proc.names:
            at: Proc | None = proc
            while at is not None and at.pid not in kept:
                kept[at.pid] = at
                at = by_pid.get(at.parent)
    return [proc for proc in family if proc.pid in kept]  # parents first, as found


class StopEscalation:
    def __init__(
        self,
        reaper: ProcessReaper,
        sleep: Callable[[float], None] = time.sleep,
        run: Callable[[Callable[[], None]], None] = in_thread,
    ) -> None:
        self.reaper = reaper
        self.sleep = sleep
        self.run = run
        self._lock = threading.Lock()
        self._ending: set[AgentProcess] = set()  # the processes `end` is stopping now

    def agent_in(self, session_id: str, runtime: str, pane_pid: int, binary: str) -> list[AgentProcess]:
        """The agent in a pane about to close and what runs it there, parents first; none when no process there runs
        as `binary`."""
        if pane_pid <= 1:
            return []
        family = self.reaper.family(pane_pid)
        agent = agent_of(family, binary)
        if not agent:  # never its command lines: they may hold a prompt or a secret
            logger.info(
                "session %s: no process runs as %s (%d in its pane)", session_id,
                os.path.basename(binary) or runtime, len(family),
            )  # fmt: skip
        return [AgentProcess(p.pid, mark) for p in agent if (mark := self.reaper.mark(p.pid))]

    def end(
        self, session_id: str, runtime: str, grace: float, processes: Sequence[AgentProcess],
        over: Callable[[], object], hung_up: bool = True,
    ) -> None:  # fmt: skip
        """Returns at once. A session was archived and these processes of its agent must go: SIGTERM, now when its
        terminal had closed before (its hangup is past), else (not `hung_up`: its pane closes only now) once the
        hangup had `grace` to end them; SIGKILL after `grace`, each only if it still is the same process; `over` is
        called last. The caller keeps them meanwhile, to ask again if this fails or the daemon restarts within the
        grace. Nothing is done to a process an earlier ask is stopping: no second SIGTERM within the grace."""
        with self._lock:
            mine = [p for p in processes if p not in self._ending]
            self._ending.update(mine)
        if not mine:
            return
        try:
            self.run(lambda: self._end(session_id, runtime, grace, mine, over, hung_up))
        except Exception:  # no thread to be had: the caller keeps them, and asks again
            self._ended(mine)
            logger.exception("session %s: ending the agent its closed terminal left running", session_id)

    def _ended(self, processes: Sequence[AgentProcess]) -> None:
        with self._lock:
            self._ending.difference_update(processes)

    def _end(
        self, session_id: str, runtime: str, grace: float, processes: Sequence[AgentProcess],
        over: Callable[[], object], hung_up: bool,
    ) -> None:  # fmt: skip
        try:
            if not hung_up:
                self.sleep(grace)
            left = [p for p in processes if self.reaper.signal_same(p.pid, p.mark, signal.SIGTERM)]
            if left:
                self.sleep(grace)
                killed = [p for p in left if self.reaper.signal_same(p.pid, p.mark, signal.SIGKILL)]
                for p in left:  # never its command line or environment, which may hold a prompt or a secret
                    logger.info(
                        "session %s: archived%s: %s pid %d sent SIGTERM%s", session_id,
                        ", its terminal closed" if hung_up else ", its agent ignored the hangup", runtime, p.pid,
                        ", then SIGKILL" if p in killed else "",
                    )  # fmt: skip
                if killed:
                    self.sleep(KILLED_SECONDS)
            over()
        except Exception:  # a background task: logged, never raised into nothing
            logger.exception("session %s: ending the agent its closed terminal left running", session_id)
        finally:
            self._ended(processes)
