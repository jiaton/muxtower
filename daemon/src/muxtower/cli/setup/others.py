"""Services somebody else wrote that run muxtower here: a launch agent with a label of its own, a user unit. Two that
start `muxtower serve` race for the port at each login, so setup names the one it finds and never adds a second beside
it unasked.

Read from the files: loaded or not, they start at the next login. Homebrew's agent is brew's (`managed.brew_plist`)."""

import plistlib
import re
import shlex
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from xml.parsers.expat import ExpatError

from muxtower.cli.setup.managed import ours, plist_path, unit_path
from muxtower.cli.setup.steps import Context

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]*")  # one that can go into a command as it is
OFF = ".off"  # launchd reads *.plist and systemd *.service only: a file named so is out of their sight


@dataclass(frozen=True)
class Other:
    name: str  # its launchd label or its unit
    path: Path
    loaded: bool = False  # launchd has it; systemd: enabled
    running: bool = False
    keeps: str = ""  # why setup does not replace it ("": it can)
    by_hand: str = ""  # what to do instead


def runs_muxtower(argv: list[str], port: int) -> bool:
    """Whether a command line is `muxtower serve` (or `-m muxtower serve`, or a shell running it) on `port`."""
    words: list[str] = []
    for arg in argv:
        words.append(arg)
        if any(c.isspace() for c in arg):
            try:
                words += shlex.split(arg)
            except ValueError:
                continue
    for at, word in enumerate(words[:-1]):
        if Path(word).name == "muxtower" and words[at + 1] == "serve":
            return "--dev" not in words[at + 2 :] and _port(words[at + 2 :], port) == str(port)
    return False


def _port(args: list[str], default: int) -> str:
    for at, arg in enumerate(args):
        if arg == "--port" and at + 1 < len(args):
            return args[at + 1]
        if arg.startswith("--port="):
            return arg.removeprefix("--port=")
    return str(default)


def _agents(ctx: Context) -> Iterator[tuple[str, Path]]:
    for path in sorted(plist_path(ctx.home).parent.glob("*.plist")):
        if path.name.startswith("homebrew.") or ours(path):
            continue
        try:
            data = plistlib.loads(path.read_bytes())
        except (OSError, ValueError, ExpatError):
            continue  # launchd cannot load it either
        if not isinstance(data, dict) or not isinstance(data.get("Label"), str):
            continue
        argv = data.get("ProgramArguments")
        if isinstance(argv, list) and runs_muxtower([str(a) for a in argv], ctx.settings.port):
            yield data["Label"], path


def _commands(text: str, key: str) -> list[str]:
    """The values a unit file gives `key` (a line may go on after a backslash)."""
    split = [line.partition("=") for line in text.replace("\\\n", " ").splitlines()]
    return [value.strip() for name, _, value in split if name.strip() == key and value.strip()]


def _units(ctx: Context) -> Iterator[tuple[str, Path, str]]:
    for path in sorted(unit_path(ctx.env, ctx.home).parent.glob("*.service")):
        if ours(path):
            continue
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        for line in _commands(text, "ExecStart"):
            try:
                argv = shlex.split(line.lstrip("-@:+!|"))
            except ValueError:
                continue
            if runs_muxtower(argv, ctx.settings.port):
                yield path.name, path, text
                break


def agents(ctx: Context) -> tuple[Other, ...]:
    found = []
    for label, path in _agents(ctx):
        if not NAME.fullmatch(label):
            found.append(Other(label, path, keeps="its label is not one setup can pass to launchctl"))
            continue
        ctx.system.found |= {label, str(path)}
        loaded, running = launchd_status(ctx, label)
        found.append(Other(label, path, loaded, running))
    return tuple(found)


def launchd_status(ctx: Context, label: str) -> tuple[bool, bool]:
    """(loaded, running) as launchd says; running when it has a process."""
    done = ctx.system.run(["launchctl", "print", f"gui/{ctx.system.uid()}/{label}"])
    if not done.ok:
        return False, False
    return True, any(line.strip().startswith("pid = ") for line in done.stdout.splitlines())


def units(ctx: Context, reachable: bool) -> tuple[Other, ...]:
    found = []
    for name, path, text in _units(ctx):
        if not reachable or not NAME.fullmatch(name):
            found.append(Other(name, path, keeps="setup cannot ask systemd about it here"))
            continue
        ctx.system.found.add(name)
        user = ["systemctl", "--user"]
        enabled = ctx.system.run([*user, "is-enabled", name]).stdout.strip() == "enabled"
        running = ctx.system.run([*user, "is-active", name]).stdout.strip() == "active"
        keeps, by_hand = _ends_sessions(ctx, name, path, text)
        found.append(Other(name, path, enabled, running, keeps, by_hand))
    return tuple(found)


def _ends_sessions(ctx: Context, name: str, path: Path, text: str) -> tuple[str, str]:
    """Why stopping the unit would end the tmux server and every agent in it, and what to do; ("", "") when not.
    systemd's own word for KillMode, as it has the unit loaded: the file may be newer than that, or have drop-ins."""
    if any(_commands(text, key) for key in ("ExecStop", "ExecStopPost")):
        return "stopping it runs a command of its own, which would end your sessions if it stops tmux", (
            f"To replace it: check ExecStop in {path}, take it out, run `systemctl --user daemon-reload`, then "
            "`muxtower setup service` again."
        )
    done = ctx.system.run(["systemctl", "--user", "show", name, "--property=KillMode", "--value"])
    if done.ok and done.stdout.strip() == "process":
        return "", ""
    return "stopping it would end your sessions (it has no KillMode=process, so tmux is stopped with it)", (
        f"To replace it: add `KillMode=process` under [Service] in {path}, run `systemctl --user daemon-reload` "
        "(nothing stops), then `muxtower setup service` again."
    )


def off_path(path: Path) -> Path:
    """Where its file goes: `<file>.off`, never over one that is there."""
    to, number = path.with_name(path.name + OFF), 2
    while to.exists() or to.is_symlink():
        to, number = path.with_name(f"{path.name}{OFF}-{number}"), number + 1
    return to
