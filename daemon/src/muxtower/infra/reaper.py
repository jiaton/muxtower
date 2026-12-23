"""Ends processes a closed pane left running (`sessions/stopping.py`): read from /proc (`procfs.py`, which
falls back to the kernel or `ps` elsewhere), signalled by pid, never by name or pattern."""

import os
import signal as signals
from pathlib import Path

from muxtower.infra.procfs import Children, alive, argv_of, process_mark, read_afresh, started_at
from muxtower.terminal.ports import Proc

FAMILY_DEPTH = 8  # generations below the pane's process: an agent, its tools, the servers they start


class ProcfsReaper:
    """`proc`: where processes are looked up. What is about to be signalled is always checked in the real one."""

    def __init__(self, proc: Path = Path("/proc")) -> None:
        self.proc = proc

    def family(self, pid: int) -> list[Proc]:
        found: list[Proc] = []
        seen: set[int] = set()
        children = Children(self.proc)
        generation = [(pid, 0)]
        for _ in range(FAMILY_DEPTH + 1):  # parents first, a generation at a time
            below: list[tuple[int, int]] = []
            for member, parent in generation:
                if member in seen:
                    continue
                seen.add(member)
                if member > 1 and member != os.getpid() and (started := started_at(member, self.proc)) is not None:
                    found.append(Proc(member, started, parent, _names(member, self.proc)))
                below += [(child, member) for child in children(member)]
            generation = below
        return found

    def running(self, proc: Proc) -> bool:
        return alive(proc.pid) and started_at(proc.pid) == proc.started

    def signal(self, pid: int, signal: int) -> None:
        try:
            os.kill(pid, signal)
        except ProcessLookupError:  # it ended between the check and the signal
            pass

    def mark(self, pid: int) -> str | None:
        return process_mark(pid, self.proc)

    def signal_same(self, pid: int, mark: str, signal: int) -> bool:
        """The process is held by a pidfd (Linux) from before it is checked: a pid given to another one between the
        check and the signal is never sent it."""
        if pid <= 1 or pid == os.getpid():
            return False
        held = None
        try:
            if hasattr(os, "pidfd_open"):
                try:
                    held = os.pidfd_open(pid)
                except ProcessLookupError:
                    return False
                except OSError:  # a kernel without it: by pid, right after the check
                    held = None
            with read_afresh():
                if process_mark(pid) != mark:
                    return False
            try:
                if held is not None:
                    signals.pidfd_send_signal(held, signal)
                else:
                    os.kill(pid, signal)
            except ProcessLookupError:
                return False
            return True
        finally:
            if held is not None:
                os.close(held)


def _names(pid: int, proc: Path) -> tuple[str, ...]:
    """The names it runs as: its executable's and its argv[0]'s, without their folders (either may be unreadable)."""
    names: list[str] = []
    try:
        names.append(os.path.basename(os.readlink(proc / str(pid) / "exe")))
    except OSError:
        pass
    argv = argv_of(pid, proc)
    if argv and argv[0]:
        names.append(Path(argv[0]).name)
    return tuple(dict.fromkeys(names))
