"""The launchd agent: written, loaded only when no daemon holds the port (RunAtLoad starts it at once)."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

from muxtower.cli.setup.files import write_atomic
from muxtower.cli.setup.managed import plist_path
from muxtower.cli.setup.others import launchd_status
from muxtower.cli.setup.steps import Context, Outcome, wait_up, yes
from muxtower.cli.setup.system import LABEL
from muxtower.cli.setup.units import plist

if TYPE_CHECKING:
    from muxtower.cli.setup.service import State


def _target(ctx: Context) -> str:
    return f"gui/{ctx.system.uid()}"


def _job(ctx: Context) -> str:
    return f"{_target(ctx)}/{LABEL}"


def status(ctx: Context) -> tuple[bool, bool]:
    """(loaded, running) as launchd says: loaded counts as enabled."""
    return launchd_status(ctx, LABEL)


def install(ctx: Context, now: "State", env: Mapping[str, str]) -> Outcome:
    path = plist_path(ctx.home)
    log = ctx.settings.state_dir / "daemon.log"
    wanted = plist(ctx.python, env, str(log))
    changed = not path.exists() or path.read_bytes() != wanted
    if changed:
        write_atomic(path, wanted, 0o644)
    details = [f"Wrote {path}" if changed else f"{path} is up to date"]
    bootstrap = f"launchctl bootstrap {_target(ctx)} {path}"
    if now.running:
        if not changed:
            return Outcome(True, "Up to date, running", details=details)
        again = f"To load it again when convenient: `launchctl bootout {_job(ctx)} && {bootstrap}`"
        return Outcome(True, "Updated; the change applies when it is loaded again (sessions keep running)",
                       [again], details, changed=True)  # fmt: skip
    if ctx.daemon.running():
        return Outcome(
            True, "Installed; takes over at your next login: a daemon started another way holds the port",
            [f"To switch now: stop that daemon, then `{bootstrap}`"], details, changed=True, warning=True,
        )  # fmt: skip
    if now.enabled:  # loaded, no process: it stopped; nothing runs to be stopped by loading it again
        ctx.system.run(["launchctl", "bootout", _job(ctx)])
    if not ctx.system.run(["launchctl", "bootstrap", _target(ctx), str(path)]).ok or not wait_up(ctx):
        return Outcome(False, "muxtower's own service did not start", [f"Its log says why: {log}"], details, changed)
    return Outcome(True, "Installed and started; it starts at each login and runs while you are logged in",
                   [f"Log: {log}"], details, changed=True)  # fmt: skip


def remove(ctx: Context, running: bool) -> Outcome:
    path = plist_path(ctx.home)
    loaded, _ = status(ctx)
    stopped = False
    if loaded and (not running or yes(ctx, "Stop the running daemon now? Your sessions keep running in tmux.", False)):
        ctx.system.run(["launchctl", "bootout", _job(ctx)])
        stopped = running
    path.unlink(missing_ok=True)
    if running and not stopped:
        said = "Removed; the daemon keeps running until you log out"
    else:
        said = "Removed, and the daemon stopped" if stopped else "Removed"
    return Outcome(True, said, details=[f"Removed {path}"], changed=True)
