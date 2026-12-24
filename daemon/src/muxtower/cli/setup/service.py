"""Step 2: muxtower as a background service: a systemd user unit (+ linger) on Linux, a launchd agent on macOS.

Nothing is installed unless the owner picks it: with no service, "Not now" is the first option (Enter, end of input
or wrong answers), and linger is asked only after the service was picked. Setup never stops or
restarts a daemon without asking (default no), and never starts the service while another daemon holds the port: it
would fail to bind and be started again and again. A service somebody else wrote that runs muxtower (`others.py`) is
named and kept, unless the owner picks to replace it (`replace.py`). It never runs sudo;
linger it cannot turn on itself is said with the command to run."""

import os
from dataclasses import dataclass, replace
from pathlib import Path

from muxtower.cli.setup import linux, macos
from muxtower.cli.setup.managed import brew_plist, ours, plist_path, unit_path
from muxtower.cli.setup.others import Other, agents, units
from muxtower.cli.setup.replace import start_own, swap
from muxtower.cli.setup.steps import Context, Mark, Option, Outcome, Status, Step
from muxtower.cli.setup.units import Carried, carried

MANUAL = "To set it up by hand: docs/install.md, Run it as a service."
MAC_FOLDERS = (
    "; may need Files & Folders access (System Settings, Privacy & Security) for ~/Documents, ~/Desktop, ~/Downloads"
)


@dataclass(frozen=True)
class State:
    kind: str  # "systemd", "launchd", or "" where setup cannot install one
    path: Path | None
    exists: bool = False
    ours: bool = False
    enabled: bool = False
    running: bool = False  # the service manager runs it now
    linger: bool | None = None
    blocker: str = ""  # why setup cannot install one here
    others: tuple[Other, ...] = ()  # services somebody else wrote that run muxtower


def install_problem(ctx: Context) -> str:
    """Why this muxtower cannot be the one a service runs; "" when it can."""
    module, prefix = os.path.realpath(ctx.module_file), os.path.realpath(ctx.prefix)
    if not module.startswith(prefix + os.sep):
        return "muxtower runs from a source checkout or an editable install here, which a service should not run"
    cache = os.path.realpath(ctx.env.get("XDG_CACHE_HOME") or ctx.home / ".cache")
    parts = Path(prefix).parts
    temporary = (prefix + os.sep).startswith((cache + os.sep, os.path.realpath(ctx.temp_dir) + os.sep))
    if temporary or ".cache" in parts or "Caches" in parts:
        return (
            "muxtower is installed for this run only (uvx, pipx run): install it with pipx, uv tool or brew first, "
            "then run `muxtower setup` again"
        )
    return ""


def blocker(ctx: Context) -> str:
    if ctx.inside_claude:
        return "setup runs inside Claude Code; run it in your own terminal"
    if ctx.platform != "darwin" and not ctx.platform.startswith("linux"):
        return "setup installs a service on Linux (systemd) and macOS (launchd) only"
    return install_problem(ctx)


def state(ctx: Context) -> State:
    why = blocker(ctx)
    if ctx.platform == "darwin":
        path = plist_path(ctx.home)
        if brew_plist(ctx.home).exists():
            return State("launchd", brew_plist(ctx.home), exists=True)
        others = agents(ctx)
        there = path.exists() and path not in [o.path for o in others]
        found = macos.status(ctx) if there else (False, False)
        return State("launchd", path, there, ours(path), found[0], found[1], None, why, others)
    if ctx.platform.startswith("linux"):
        path = unit_path(ctx.env, ctx.home)
        reachable = not ctx.inside_claude and linux.reachable(ctx)
        if not why and not reachable:
            why = "no systemd user manager here (a container, WSL, or no login session)"
        others = units(ctx, reachable)
        there = path.exists() and path not in [o.path for o in others]
        if not reachable or (why and not ours(path)):
            return State("systemd", path, there, ours(path), blocker=why, others=others)
        enabled, running = linux.status(ctx) if there else (False, False)
        return State("systemd", path, there, ours(path), enabled, running, linux.linger(ctx), why, others)
    return State("", None, blocker=why)


def _short(ctx: Context, path: Path) -> str:
    return f"~/{path.relative_to(ctx.home)}" if path.is_relative_to(ctx.home) else str(path)


def _named(ctx: Context, others: tuple[Other, ...]) -> str:
    return ", ".join(f"{o.name} ({_short(ctx, o.path)})" for o in others)


def describe(ctx: Context, now: State) -> Status:
    if now.path is not None and now.path.name.startswith("homebrew."):
        return Status(Mark.OK, "brew services runs muxtower (left to brew)")
    if now.others:
        named = _named(ctx, now.others)
        if now.exists and now.ours:
            return Status(Mark.WARNING, f"two services run muxtower and race for the port: both start at login: "
                          f"muxtower's own and {named}")  # fmt: skip
        if len(now.others) > 1:
            return Status(Mark.WARNING, f"{len(now.others)} services you wrote run muxtower and race at login: {named}")
        if now.others[0].running:
            return Status(Mark.OK, f"a service you wrote runs muxtower: {named}, running now")
        return Status(Mark.WARNING, f"a service you wrote runs muxtower: {named}, not running")
    if now.exists and not now.ours:
        return Status(Mark.OK, f"a service file you wrote is there, left alone ({now.path})")
    if now.blocker and not now.exists:
        return Status(Mark.WARNING, f"not available: {now.blocker}")
    if not now.exists:
        return Status(Mark.OK, "not installed (optional: `muxtower run` starts the daemon)")
    mark = Mark.OK if now.running else Mark.WARNING
    if now.running:
        said = f"installed ({now.kind}), running"
    elif now.kind == "systemd" and not now.enabled:
        said = f"installed ({now.kind}), not enabled"
    elif ctx.daemon.running():
        said = f"installed ({now.kind}), not running; a daemon not run by the service holds the port"
    else:
        said = f"installed ({now.kind}), not running"
    if now.linger is not None:
        said += "; runs while logged out (linger)" if now.linger else "; only while you are logged in (no linger)"
    return Status(mark, said)


def current(ctx: Context) -> Status:
    return describe(ctx, state(ctx))


def options(ctx: Context) -> list[Option]:
    now = state(ctx)
    later = Option("later", "Not now", "start it with `muxtower run` as before")
    can_go = bool(now.others) and not any(o.keeps for o in now.others) and not now.blocker
    if now.others and not (now.exists and now.ours):
        keep = Option("keep", "Keep it", "nothing is written")
        what = "it" if len(now.others) == 1 else "them"
        files = ", ".join(o.path.name for o in now.others)
        swap_it = Option("replace", f"Replace {what} with muxtower's own",
                         f"stops {what}, renames {files} to end in .off, starts muxtower's own; your sessions keep "
                         f"running. {'Its' if len(now.others) == 1 else 'Their'} own options and variables aren't "
                         "carried over" + (MAC_FOLDERS if now.kind == "launchd" else ""))  # fmt: skip
        return [keep, swap_it] if can_go else [keep]
    if now.exists and not now.ours:
        return [Option("keep", "Keep as it is")]
    if now.blocker and not now.exists:
        return [later]
    if not now.exists:
        what = "systemd user unit" if now.kind == "systemd" else "launchd agent"
        detail = f"a {what}: starts at login, started again if it stops"
        return [later, Option("install", "Install it", detail + (MAC_FOLDERS if now.kind == "launchd" else ""))]
    keep = Option("keep", "Keep as it is")
    remove = Option("remove", "Remove muxtower's own" if now.others else "Remove it",
                    "your sessions keep running in tmux")  # fmt: skip
    if now.blocker:  # setup's own file, from an install that cannot write it again: keep it or remove it
        return [keep, remove] if not ctx.inside_claude else [keep]
    names = ", ".join(o.name for o in now.others)
    drop = Option("drop_other", f"Remove {names}", "stops it and renames its file to end in .off; muxtower's own takes "
                  "over; your sessions keep running")  # fmt: skip
    update = Option("install", "Update muxtower's own" if now.others else "Update it",
                    "write it again with this install's paths and this terminal's PATH")  # fmt: skip
    return [keep, *([drop] if can_go else []), update, remove]


def path_notes(found: Carried) -> list[str]:
    """One line for the PATH entries a service file does not carry."""
    if not found.dropped:
        return []
    gone, venv = len(found.missing), bool(found.virtualenv)
    folders = f"{gone} folder{'s' if gone != 1 else ''} that {'do' if gone != 1 else 'does'}n't exist"
    said = " and ".join(([folders] if gone else []) + (["the active virtualenv's"] if venv else []))
    return [f"PATH: {said} {'was' if gone + venv == 1 else 'were'} left out (--verbose lists them)"]


def apply(ctx: Context, option: Option) -> Outcome:
    now = state(ctx)
    if option.key == "later":
        return Outcome(True, "Not installed: `muxtower run` starts the daemon when you need it")
    if option.key == "keep":
        why = [line for o in now.others if o.keeps for line in (f"{o.name} is not replaced: {o.keeps}", o.by_hand)]
        return Outcome(True, "Kept as it is", [line for line in why if line])
    systemd = now.kind == "systemd"
    if option.key == "remove" and now.ours and not ctx.inside_claude:  # removing setup's own file needs no install
        return linux.remove(ctx, now.running) if systemd else macos.remove(ctx, now.running)
    if now.blocker:
        details = []
        if systemd and option.key == "install" and not ctx.inside_claude and not install_problem(ctx):
            try:
                details = ["The unit setup would write:", *linux.text(ctx).splitlines()]
            except ValueError as exc:
                details = [str(exc)]
        return Outcome(False, f"Not available: {now.blocker}", [MANUAL, *details])
    if option.key in ("replace", "drop_other") and (not now.others or any(o.keeps for o in now.others)):
        return Outcome(False, "Nothing was replaced: the service there is not one setup can stop safely")
    if option.key == "drop_other":
        return swap(ctx, now.others, lambda: start_own(ctx), fresh=False)
    if option.key != "replace" and now.others and not now.ours:
        return Outcome(False, f"Nothing changed: {_named(ctx, now.others)} runs muxtower already")
    if option.key not in ("install", "replace"):
        return Outcome(False, "Nothing to remove: setup installed no service here")
    if now.exists and not now.ours:
        return Outcome(False, f"{now.path} was not written by setup: remove it first, or keep it")
    found = carried(ctx.env)
    write = linux.install if systemd else macos.install
    try:
        if option.key == "replace":
            done = swap(ctx, now.others, lambda: write(ctx, state(ctx), found.env), fresh=True)
        else:
            done = write(ctx, now, found.env)
    except (OSError, ValueError) as exc:
        return Outcome(False, f"Not installed: {exc}", [MANUAL])
    left_out = [f"PATH leaves out {d}" for d in found.dropped]
    details = [*done.details, f"Carries: {', '.join(found.env)}", *left_out]
    return replace(done, notes=done.notes + (path_notes(found) if done.ok else []), details=details)


SERVICE = Step(
    "service",
    "Background service",
    "How should muxtower run in the background?",
    current,
    options,
    apply,
)
