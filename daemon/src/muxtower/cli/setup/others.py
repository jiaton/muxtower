"""Services somebody else wrote that run muxtower here: a launch agent with a label of its own, a user unit. Two that
start `muxtower serve` race for the port at each login, so setup names the one it finds and never adds a second beside
it unasked.

Read from the files: loaded or not, they start at the next login. Homebrew's agent is brew's (`managed.brew_plist`)."""

import plistlib
import re
import shlex
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from xml.parsers.expat import ExpatError

from muxtower.cli.setup.managed import ours, plist_path, unit_path
from muxtower.cli.setup.steps import Context
from muxtower.config import load_settings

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


def runs_muxtower(argv: list[str], port: int, default: int | None = None) -> bool:
    """Whether a command line is `muxtower serve` (or `-m muxtower serve`, or a shell running it) on `port`;
    `default`: the port it takes when the line names none (none: `port`)."""
    words = _words(argv)
    for at, word in enumerate(words[:-1]):
        if Path(word).name == "muxtower" and words[at + 1] == "serve":
            rest = words[at + 2 :]
            return "--dev" not in rest and _port(rest, port if default is None else default) == str(port)
    return False


def _words(argv: list[str]) -> list[str]:
    """Its arguments, and the words of those that hold a command line themselves (`sh -c`)."""
    words: list[str] = []
    for arg in argv:
        words.append(arg)
        if any(c.isspace() for c in arg):
            try:
                words += shlex.split(arg)
            except ValueError:
                continue
    return words


def _port(args: list[str], default: int) -> str:
    for at, arg in enumerate(args):
        if arg == "--port" and at + 1 < len(args):
            return args[at + 1]
        if arg.startswith("--port="):
            return arg.removeprefix("--port=")
    return str(default)


OWN_FOLDERS = ("MUXTOWER_CONFIG", "MUXTOWER_STATE_DIR")


def _serves(ctx: Context, argv: list[str], given: Mapping[str, str]) -> tuple[bool, str]:
    """(whether it serves on this port, why it is another muxtower all the same: a config or state folder of its
    own). `given`: the variables its service sets; those set on the command line count too."""
    line = {name: value for name, value in _assigned(_words(argv)) if name.startswith("MUXTOWER_")}
    env = {name: value.replace("%h", str(ctx.home)) for name, value in {**given, **line}.items()}
    settings = ctx.settings
    here = dict(zip(OWN_FOLDERS, (settings.config_file, settings.state_dir), strict=True))
    own = [n for n in OWN_FOLDERS if env.get(n) and not _same(Path(env[n]), here[n])]
    port: int | None = settings.port
    try:
        if OWN_FOLDERS[0] in own:
            port = load_settings(Path(env[OWN_FOLDERS[0]]), env={}).port
        if env.get("MUXTOWER_PORT"):
            port = int(env["MUXTOWER_PORT"])
    except (OSError, ValueError):
        port = settings.port  # not told: taken for this one, so named and kept
    why = f"it is another muxtower, with its own {' and '.join(own)}, though on the same port" if own else ""
    return runs_muxtower(argv, settings.port, port), why


def _same(one: Path, other: Path | None) -> bool:
    return other is not None and one.expanduser().resolve() == other.expanduser().resolve()


def _agents(ctx: Context) -> Iterator[tuple[str, Path, str]]:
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
        given = data.get("EnvironmentVariables")
        if not isinstance(argv, list):
            continue
        env = {str(k): str(v) for k, v in given.items()} if isinstance(given, dict) else {}
        serves, separate = _serves(ctx, [str(a) for a in argv], env)
        if serves:
            yield data["Label"], path, separate


def _commands(text: str, key: str) -> list[str]:
    """The values a unit file gives `key` (a line may go on after a backslash)."""
    split = [line.partition("=") for line in text.replace("\\\n", " ").splitlines()]
    return [value.strip() for name, _, value in split if name.strip() == key and value.strip()]


def _assigned(words: list[str]) -> Iterator[tuple[str, str]]:
    for word in words:
        name, sep, value = word.partition("=")
        if sep:
            yield name, value


def _variables(text: str) -> dict[str, str]:
    """What a unit's `Environment=` lines set."""
    found: dict[str, str] = {}
    for line in _commands(text, "Environment"):
        try:
            words = shlex.split(line)
        except ValueError:
            continue
        found |= dict(_assigned(words))
    return found


def _units(ctx: Context) -> Iterator[tuple[str, Path, str, str]]:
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
            serves, separate = _serves(ctx, argv, _variables(text))
            if serves:
                yield path.name, path, text, separate
                break


def agents(ctx: Context) -> tuple[Other, ...]:
    found = []
    for label, path, separate in _agents(ctx):
        if not NAME.fullmatch(label):
            found.append(Other(label, path, keeps="its label is not one setup can pass to launchctl"))
            continue
        ctx.system.found |= {label, str(path)}
        loaded, running = launchd_status(ctx, label)
        found.append(Other(label, path, loaded, running, separate))
    return tuple(found)


def launchd_status(ctx: Context, label: str) -> tuple[bool, bool]:
    """(loaded, running) as launchd says; running when it has a process."""
    done = ctx.system.run(["launchctl", "print", f"gui/{ctx.system.uid()}/{label}"])
    if not done.ok:
        return False, False
    return True, any(line.strip().startswith("pid = ") for line in done.stdout.splitlines())


def units(ctx: Context, reachable: bool) -> tuple[Other, ...]:
    found = []
    for name, path, text, separate in _units(ctx):
        if not reachable or not NAME.fullmatch(name):
            found.append(Other(name, path, keeps="setup cannot ask systemd about it here"))
            continue
        ctx.system.found.add(name)
        user = ["systemctl", "--user"]
        enabled = ctx.system.run([*user, "is-enabled", name]).stdout.strip() == "enabled"
        running = ctx.system.run([*user, "is-active", name]).stdout.strip() == "active"
        keeps, by_hand = (separate, "") if separate else _ends_sessions(ctx, name, path, text)
        if not keeps:  # last: what it says to do by hand stops the unit
            keeps, by_hand = _lost_by_disable(name, path, text, enabled)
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


def _lost_by_disable(name: str, path: Path, text: str, enabled: bool) -> tuple[str, str]:
    """Why the unit could not be put back; ("", "") when it can. `systemctl disable` deletes every link to it in the
    folder: the unit file itself where that is a link, and a `.wants` link `enable` would not make again."""
    if path.is_symlink():
        return "its file is a link, which `systemctl --user disable` deletes, so it could not be put back", (
            f"To replace it: run `systemctl --user disable --now {name}` (the file it links to stays; your sessions "
            "keep running), then `muxtower setup service` again."
        )
    linked = enabled or any(link.is_symlink() for kind in ("wants", "requires") for link in
                            path.parent.glob(f"*.{kind}/{name}"))  # fmt: skip
    if linked and not _installs(text):
        return "it was enabled by a link made by hand, which `systemctl --user enable` would not make again", (
            f"To replace it: add a line `[Install]` and a line `WantedBy=default.target` at the end of {path}, run "
            "`systemctl --user daemon-reload` (nothing stops), then `muxtower setup service` again."
        )
    return "", ""


def _installs(text: str) -> bool:
    """Whether `systemctl enable` makes a link that starts it: WantedBy or RequiredBy under [Install]."""
    section = ""
    for line in text.replace("\\\n", " ").splitlines():
        line = line.strip()
        if line.startswith("["):
            section = line
        name, _, value = line.partition("=")
        if section == "[Install]" and name.strip() in ("WantedBy", "RequiredBy") and value.strip():
            return True
    return False


def off_path(path: Path) -> Path:
    """Where its file goes: `<file>.off`, never over one that is there."""
    to, number = path.with_name(path.name + OFF), 2
    while to.exists() or to.is_symlink():
        to, number = path.with_name(f"{path.name}{OFF}-{number}"), number + 1
    return to
