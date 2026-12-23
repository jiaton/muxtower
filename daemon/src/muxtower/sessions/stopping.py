"""An agent that ignores tmux's hangup keeps running when muxtower closes its pane, holding its port, its
files and its memory. A runtime that says so (`[stop] escalate`) has its agent, recorded before the pane
closes, sent SIGTERM `grace_seconds` after it closed, and SIGKILL `grace_seconds` later, in the background.
The agent is what of the pane's processes runs as the runtime's declared `binary` (its executable's or its
argv[0]'s name), with the processes between it and the pane: never what it started, which may be meant to
outlive it (`nohup ./server &`), and nothing at all when no process runs as that binary. Only those, by pid,
each checked to be the same one (its start time): a pid given since to another process is left alone. What
a session keeps (archive = end + keep) is written before its pane closes: this changes how surely it ends,
never what is kept.

The waits and signals run in a daemon thread each: a daemon stopped or restarted within the grace sends
none of them (what it recorded is not kept), and the processes are left as the hangup left them. Not so the agent
of a session archived with its terminal closed (`end_left`), which is kept."""

import logging
import os
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from muxtower.runtimes.spec import StopConfig
from muxtower.terminal.ports import Proc, ProcessReaper

logger = logging.getLogger("muxtower.sessions")

KILLED_SECONDS = 0.5  # for a process sent SIGKILL to be gone


def in_thread(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="stop-escalation", daemon=True).start()


@dataclass(frozen=True)
class Closing:
    """A pane about to close, and what ran in it."""

    session_id: str
    runtime: str
    grace: float
    family: list[Proc]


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
        self._ending: set[tuple[int, str]] = set()  # the processes `end_left` is stopping now

    def before_close(
        self, session_id: str, runtime: str, stop: StopConfig | None, pane_pid: int, binary: str
    ) -> Closing | None:
        """Its agent in the pane, read before it closes; None when its runtime does not escalate, or no process
        there runs as its `binary`."""
        if stop is None or not stop.escalate or pane_pid <= 1:
            return None
        family = self.reaper.family(pane_pid)
        agent = agent_of(family, binary)
        if not agent:  # never its command lines: they may hold a prompt or a secret
            logger.info(
                "session %s: no process runs as %s (%d in its pane); hangup only", session_id,
                os.path.basename(binary) or runtime, len(family),
            )  # fmt: skip
            return None
        return Closing(session_id, runtime, stop.grace_seconds, agent)

    def after_close(self, closing: Closing) -> None:
        """Returns at once; the signals, if any are needed, follow in the background."""
        self.run(lambda: self._escalate(closing))

    def end_left(
        self, session_id: str, runtime: str, grace: float, pid: int, mark: str, over: Callable[[], object],
        hung_up: bool = True,
    ) -> None:  # fmt: skip
        """Returns at once. A session was archived and its agent (`left_running.py`) must go, whatever its runtime
        says of `[stop] escalate`: SIGTERM to that one process, now when its terminal had closed before (its hangup is
        past), else (not `hung_up`: its pane closes only now) once the hangup had `grace` to end it; SIGKILL after
        `grace`, each only if it still is the same process; `over` is called last. The
        caller keeps it meanwhile, to ask again if this fails or the daemon restarts within the grace. Nothing is done
        while an earlier ask for that process is under way: no second SIGTERM within the grace."""
        with self._lock:
            if (pid, mark) in self._ending:
                return
            self._ending.add((pid, mark))
        try:
            self.run(lambda: self._end_left(session_id, runtime, grace, pid, mark, over, hung_up))
        except Exception:  # no thread to be had: the caller keeps it, and asks again
            self._ended(pid, mark)
            logger.exception("session %s: ending the agent its closed terminal left running", session_id)

    def _ended(self, pid: int, mark: str) -> None:
        with self._lock:
            self._ending.discard((pid, mark))

    def _end_left(
        self, session_id: str, runtime: str, grace: float, pid: int, mark: str, over: Callable[[], object],
        hung_up: bool,
    ) -> None:  # fmt: skip
        try:
            if not hung_up:
                self.sleep(grace)
            if not self.reaper.signal_same(pid, mark, signal.SIGTERM):
                over()
                return
            self.sleep(grace)
            killed = self.reaper.signal_same(pid, mark, signal.SIGKILL)
            logger.info(
                "session %s: archived%s: %s pid %d sent SIGTERM%s", session_id,
                " with its terminal closed" if hung_up else ", and its agent ignored the hangup", runtime, pid,
                ", then SIGKILL" if killed else "",
            )  # fmt: skip
            if killed:
                self.sleep(KILLED_SECONDS)
            over()
        except Exception:  # a background task: logged, never raised into nothing
            logger.exception("session %s: ending the agent its closed terminal left running", session_id)
        finally:
            self._ended(pid, mark)

    def _escalate(self, closing: Closing) -> None:
        try:
            self.sleep(closing.grace)
            left = [proc for proc in closing.family if self.reaper.running(proc)]
            if not left:
                return
            for proc in left:
                self.reaper.signal(proc.pid, signal.SIGTERM)
            self.sleep(closing.grace)
            killed = {proc.pid for proc in left if self.reaper.running(proc)}
            for pid in killed:
                self.reaper.signal(pid, signal.SIGKILL)
            for proc in left:  # never its command line or environment, which may hold a prompt or a secret
                logger.info(
                    "session %s: %s pid %d ignored the hangup; SIGTERM%s", closing.session_id, closing.runtime,
                    proc.pid, ", then SIGKILL" if proc.pid in killed else "",
                )  # fmt: skip
        except Exception:  # a background task: logged, never raised into nothing
            logger.exception("session %s: ending what its pane left running", closing.session_id)
