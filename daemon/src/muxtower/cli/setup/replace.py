"""Replacing a service somebody else wrote (`others.py`) with muxtower's own, only when the owner picks it: it is
stopped, its file moved to `<file>.off`, and muxtower's own started. When that one does not come up, everything is put
back. The tmux server is not touched: launchd stops only the daemon's own processes, and a unit that would take it
along is never offered (`Other.keeps`)."""

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from muxtower.cli.setup import linux, macos
from muxtower.cli.setup.managed import ours, plist_path, start_installed, unit_path
from muxtower.cli.setup.others import Other, launchd_status, off_path
from muxtower.cli.setup.steps import Context, Outcome, wait_up
from muxtower.cli.setup.system import LABEL, UNIT

SECONDS = 20.0  # launchd gives a job this long to end


@dataclass(frozen=True)
class Aside:
    other: Other
    file: Path  # where its file is now


def _mac(ctx: Context) -> bool:
    return ctx.platform == "darwin"


def _start(ctx: Context, other: Other) -> bool:
    """As it was before: loaded (and so started), or enabled and started."""
    if _mac(ctx):
        if not other.loaded or launchd_status(ctx, other.name)[0]:  # it never ended
            return True
        return ctx.system.run(["launchctl", "bootstrap", f"gui/{ctx.system.uid()}", str(other.path)]).ok
    ok = ctx.system.run([*linux.USER, "daemon-reload"]).ok
    if other.loaded:
        ok = ctx.system.run([*linux.USER, "enable", other.name]).ok and ok
    if other.running:
        ok = ctx.system.run([*linux.USER, "start", other.name]).ok and ok
    return ok


def _stop(ctx: Context, other: Other) -> bool:
    if _mac(ctx):
        if not other.loaded:
            return True
        ctx.system.run(["launchctl", "bootout", f"gui/{ctx.system.uid()}/{other.name}"])
        end = ctx.clock() + SECONDS  # bootout may return before the job has ended
        while launchd_status(ctx, other.name)[0]:
            if ctx.clock() >= end:
                return False
            ctx.sleep(0.5)
        return True
    if other.running and not ctx.system.run([*linux.USER, "stop", other.name]).ok:
        return False
    return not other.loaded or ctx.system.run([*linux.USER, "disable", other.name]).ok


def _own_runs(ctx: Context) -> bool:
    path = plist_path(ctx.home) if _mac(ctx) else unit_path(ctx.env, ctx.home)
    return ours(path) and (macos if _mac(ctx) else linux).status(ctx)[1]


def _undo_own(ctx: Context) -> None:
    """Muxtower's own out again. Only a file setup wrote: the other one may have the same name, not moved yet."""
    if not ours(plist_path(ctx.home) if _mac(ctx) else unit_path(ctx.env, ctx.home)):
        return
    if _mac(ctx):
        if macos.status(ctx)[0]:
            ctx.system.run(["launchctl", "bootout", f"gui/{ctx.system.uid()}/{LABEL}"])
        plist_path(ctx.home).unlink(missing_ok=True)
        return
    for sub in ("stop", "disable"):
        ctx.system.run([*linux.USER, sub, UNIT])
    unit_path(ctx.env, ctx.home).unlink(missing_ok=True)


def _back(ctx: Context, moved: list[Aside]) -> Outcome:
    failed = []
    for one in reversed(moved):
        try:
            if one.file != one.other.path:
                os.rename(one.file, one.other.path)
            back = _start(ctx, one.other)
        except OSError:
            back = False
        if not back:
            failed.append(
                f"Could not put back {one.other.name}: its file is {one.file}, it belongs at {one.other.path}"
            )
    names = ", ".join(one.other.name for one in moved)
    return Outcome(False, f"Not replaced; {names} was put back" if not failed else "Not replaced", failed)


def swap(ctx: Context, others: tuple[Other, ...], own: Callable[[], Outcome], fresh: bool) -> Outcome:
    """The others out, then `own` (which starts muxtower's own service); on failure or Ctrl-C all of it back.
    `fresh`: muxtower's own is new, so putting back removes it."""
    moved: list[Aside] = []

    def undo(why: Outcome) -> Outcome:
        if fresh:
            _undo_own(ctx)
        put = _back(ctx, moved)
        return Outcome(False, put.result, [why.result, *why.notes, *put.notes], why.details, changed=bool(put.notes))

    try:
        for other in others:
            moved.append(Aside(other, other.path))  # put back from here on, whatever happens next
            if not _stop(ctx, other):
                return undo(Outcome(False, f"{other.name} could not be stopped"))
            to = off_path(other.path)
            os.rename(other.path, to)
            moved[-1] = Aside(other, to)
        if not _mac(ctx):
            ctx.system.run([*linux.USER, "daemon-reload"])
        done = own()
    except (OSError, ValueError) as exc:
        return undo(Outcome(False, str(exc)))
    except KeyboardInterrupt:
        if not _own_runs(ctx):  # halfway: never leave the machine with neither
            put = undo(Outcome(False, "Stopped"))
            ctx.screen.status(put.mark, put.result)
            for note in put.notes:
                ctx.screen.note(note)
        raise
    if not done.ok:
        return undo(done)
    aside = [f"{one.other.name} was moved to {one.file}" for one in moved]
    return Outcome(True, done.result, aside + done.notes, done.details, changed=True, warning=done.warning)


def start_own(ctx: Context) -> Outcome:
    """Muxtower's own service, installed before, now that the port is free."""
    if start_installed(ctx.system, ctx.platform, ctx.env, ctx.home) and wait_up(ctx):
        return Outcome(True, "Only muxtower's own service is left, and it runs")
    return Outcome(False, "muxtower's own service did not start")
