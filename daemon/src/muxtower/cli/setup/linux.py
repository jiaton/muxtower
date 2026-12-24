"""The systemd user unit: written, enabled, started only when no daemon holds the port; linger without sudo."""

from collections.abc import Mapping
from typing import TYPE_CHECKING

from muxtower.cli.setup.files import write_atomic
from muxtower.cli.setup.managed import unit_path
from muxtower.cli.setup.steps import Context, Outcome, wait_up, yes
from muxtower.cli.setup.system import UNIT
from muxtower.cli.setup.units import carried, unit

if TYPE_CHECKING:
    from muxtower.cli.setup.service import State

USER = ["systemctl", "--user"]
LINGER = (
    "Turn on linger? It keeps muxtower running when you're logged out and starts it at boot; "
    "changes a system setting via loginctl."
)


def reachable(ctx: Context) -> bool:
    return ctx.system.run([*USER, "show-environment"]).ok


def status(ctx: Context) -> tuple[bool, bool]:
    """(enabled, running) as systemd says."""
    enabled = ctx.system.run([*USER, "is-enabled", UNIT]).stdout.strip() == "enabled"
    running = ctx.system.run([*USER, "is-active", UNIT]).stdout.strip() == "active"
    return enabled, running


def linger(ctx: Context) -> bool | None:
    done = ctx.system.run(["loginctl", "show-user", ctx.system.user(), "--property=Linger", "--value"])
    return {"yes": True, "no": False}.get(done.stdout.strip()) if done.ok else None


def text(ctx: Context, env: Mapping[str, str] | None = None) -> str:
    return unit(ctx.python, carried(ctx.env).env if env is None else env)


def install(ctx: Context, now: "State", env: Mapping[str, str]) -> Outcome:
    path = unit_path(ctx.env, ctx.home)
    wanted = text(ctx, env)
    changed = not path.exists() or path.read_text() != wanted
    details = [f"Wrote {path}" if changed else f"{path} is up to date"]
    if changed:
        write_atomic(path, wanted.encode(), 0o644)
        if not ctx.system.run([*USER, "daemon-reload"]).ok:
            return Outcome(
                False, "Not installed: `systemctl --user daemon-reload` failed", details=details, changed=True
            )
    if not now.enabled:
        if not ctx.system.run([*USER, "enable", UNIT]).ok:
            return Outcome(
                False, f"Not installed: `systemctl --user enable {UNIT}` failed", details=details, changed=True
            )
        details.append("Enabled: it starts when you log in")
    done = changed or not now.enabled
    warning = False
    if now.running:
        said, notes = "Up to date, running", []
        if changed:
            said = "Updated; the change applies when it restarts (sessions keep running)"
            notes = ["To restart it when convenient: `systemctl --user restart muxtower`"]
    elif ctx.daemon.running():
        warning = True
        said = "Installed; takes over at the next login or boot: a daemon started another way holds the port"
        notes = ["To switch now: stop that daemon, then `systemctl --user start muxtower`"]
    elif ctx.system.run([*USER, "start", UNIT]).ok and wait_up(ctx):
        done = True
        said, notes = "Installed and started; it starts at each login", ["Log: `journalctl --user -u muxtower`"]
    else:
        return Outcome(
            False, "muxtower's own service did not start", ["`journalctl --user -u muxtower` says why"], details, done
        )
    lingers, changed_linger, problem = _linger(ctx, now.linger)
    return Outcome(True, said, notes + lingers, details, changed=done or changed_linger, warning=warning or problem)


def _linger(ctx: Context, on: bool | None) -> tuple[list[str], bool, bool]:
    """(what to say, whether it was turned on, whether it could not be). Asked only after the owner picked the
    service: Enter is yes, but no answer (Ctrl-D) changes no setting."""
    if on is not False:
        return [], False, False
    if not yes(ctx, LINGER, True, no_answer=False):
        return ["Linger off: muxtower runs while you are logged in"], False, False
    if ctx.system.run(["loginctl", "--no-ask-password", "enable-linger"]).ok:
        return ["Linger on: muxtower keeps running while you are logged out and starts at boot"], True, False
    return (
        [
            f"Linger needs an administrator here: run `sudo loginctl enable-linger {ctx.system.user()}`. "
            "Until then muxtower runs only while you are logged in"
        ],
        False,
        True,
    )


def remove(ctx: Context, running: bool) -> Outcome:
    path = unit_path(ctx.env, ctx.home)
    said = "Removed"
    if running:
        said = "Removed; the daemon keeps running until it stops, and no longer starts at login"
        if yes(ctx, "Stop the running daemon now? Your sessions keep running in tmux.", False):
            if ctx.system.run([*USER, "stop", UNIT]).ok:
                said = "Removed, and the daemon stopped"
    ctx.system.run([*USER, "disable", UNIT])
    path.unlink(missing_ok=True)
    ctx.system.run([*USER, "daemon-reload"])
    notes = []
    if linger(ctx):
        notes = [f"Linger stays on (other services may use it): `loginctl disable-linger {ctx.system.user()}`"]
    return Outcome(True, said, notes, [f"Removed {path}"], changed=True)
