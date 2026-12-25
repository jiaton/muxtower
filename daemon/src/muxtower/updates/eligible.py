"""Whether the hub can install a release on itself, and with which tool: read once from the install, never from
the request. When it cannot, the app shows the copyable commands with the reason.

It can only in an environment of its own (a venv, pipx's, uv's) that it may write, outside a container (an
install there is lost when the container is made again: rebuild the image), with the tool that made it found
(pipx at least 1.0; proved on 1.0.0, 1.1.0, 1.4.3, 1.17.10 and 1.21.4, each with the backends it has: its
`upgrade` keeps the record unpinned and the venv in place, `steps.py`).
Never a system Python (sudo, PEP 668), never a `--user` install, never a Homebrew keg (brew owns the Cellar).

A node that follows its hub (`nodes/update.py`) goes by the same, but where the tool is not known or uv not found
its environment's own pip will do (`node_eligibility`): it always updated itself with that."""

import importlib.util
import os
import re
import shutil
import subprocess
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

from muxtower.updates.install import Install
from muxtower.updates.models import InstallKind
from muxtower.updates.steps import pipx_backend

PIPX_OLDEST = (1, 0)
UV_ELSEWHERE = ("target", "prefix")  # uv's own settings, under [pip], that send an install to another folder
# Off a service's PATH: where pipx and uv are usually installed.
PLACES = ("~/.local/bin", "~/.cargo/bin", "/opt/homebrew/bin", "/usr/local/bin")
CONTAINER_MARKS = ("/.dockerenv", "/run/.containerenv")


@dataclass(frozen=True)
class Eligibility:
    tool: str | None  # pipx or uv, by path; None for pip, or when it cannot
    cannot: str | None  # None: it can
    uv: str | None = None  # a venv pipx made with uv: the uv pipx is to find on PATH (None: its own, bundled)


class Where(StrEnum):
    BREW = "brew"
    CONTAINER = "container"
    SYSTEM = "system"  # a system Python, or a --user install into one
    READ_ONLY = "read_only"


@dataclass(frozen=True)
class NotItsOwn:
    where: Where
    why: str


def not_its_own(
    install: Install,
    *,
    base_prefix: str,
    environ: Mapping[str, str] = os.environ,
    exists: Callable[[str], bool] = os.path.exists,
    writable: Callable[[str], bool] = lambda p: os.access(p, os.W_OK),
) -> NotItsOwn | None:
    """Why muxtower may not change the environment it runs from; None: it is its own (a venv, pipx's, uv's)."""
    if install.kind == InstallKind.BREW:
        return NotItsOwn(
            Where.BREW, f"Homebrew manages muxtower here: run `{install.commands[0]}`, then restart muxtower (brew"
            " removes the running version at once)"
        )  # fmt: skip
    if "container" in environ or any(exists(mark) for mark in CONTAINER_MARKS):
        return NotItsOwn(Where.CONTAINER, "muxtower runs in a container here: rebuild the image")
    if install.prefix == base_prefix:
        return NotItsOwn(
            Where.SYSTEM, "muxtower is installed in the system's Python, not an environment of its own"
        )  # fmt: skip
    if not writable(install.prefix):
        return NotItsOwn(Where.READ_ONLY, "muxtower's environment cannot be written by this daemon")
    return None


def find_tool(name: str, path: str | None = None) -> str | None:
    found = shutil.which(name, path=path)
    if found:
        return found
    for place in PLACES:
        candidate = os.path.join(os.path.expanduser(place), name)
        if os.access(candidate, os.X_OK):
            return candidate
    return None


def uv_elsewhere(start: Path, environ: Mapping[str, str] = os.environ) -> Path | None:
    """The uv settings file that sends what uv installs outside the environment it is told, if one does. Turning uv's
    settings off instead would lose the owner's index, without which uv finds nothing in its cache. `start`: the folder
    uv runs in, as it reads the nearest `uv.toml` (or `pyproject.toml` with `[tool.uv]`) from there up."""
    if environ.get("UV_NO_CONFIG", "").lower() in ("1", "true", "yes", "on"):
        return None
    if named := environ.get("UV_CONFIG_FILE"):
        return Path(named) if _elsewhere(_toml(Path(named))) else None
    for folder in (start, *start.parents):
        if own := _toml(folder / "uv.toml"):
            found, at = own, folder / "uv.toml"
        else:
            found, at = _toml(folder / "pyproject.toml").get("tool", {}).get("uv"), folder / "pyproject.toml"
        if found:
            if _elsewhere(found):
                return at
            break
    home = environ.get("XDG_CONFIG_HOME") or os.path.join(environ.get("HOME") or os.path.expanduser("~"), ".config")
    shared = [d for d in (environ.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(os.pathsep) if d]
    for file in (Path(home) / "uv/uv.toml", *(Path(d) / "uv/uv.toml" for d in shared), Path("/etc/uv/uv.toml")):
        if _elsewhere(_toml(file)):
            return file
    return None


def _toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text())
    except (OSError, ValueError):  # none, or one uv cannot read either: then its download fails, nothing changed
        return {}


def _elsewhere(settings: dict[str, Any]) -> bool:
    pip = settings.get("pip")
    return isinstance(pip, dict) and any(pip.get(name) for name in UV_ELSEWHERE)


def _version(text: str) -> tuple[int, ...] | None:
    found = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    return tuple(int(n) for n in found.groups() if n is not None) if found else None


def pipx_version(pipx: str) -> tuple[int, ...] | None:
    try:
        done = subprocess.run([pipx, "--version"], capture_output=True, text=True, timeout=20, check=False)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        return None
    return _version(done.stdout) if done.returncode == 0 else None


def bundled_uv(pipx: str) -> str | None:
    """The uv pipx carries itself (`pipx[uv]`), which it prefers to one on PATH: asked of pipx's own interpreter."""
    try:
        with open(pipx, "rb") as script:
            first = script.readline(512)
    except OSError:
        return None
    if not first.startswith(b"#!"):
        return None
    python = first[2:].decode(errors="replace").strip().split()
    if not python:
        return None
    try:
        done = subprocess.run(  # noqa: S603 - pipx's own interpreter, from its script
            [*python, "-I", "-c", "import uv; print(uv.find_uv_bin())"],
            capture_output=True, text=True, timeout=20, check=False,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    found = done.stdout.strip()
    return found if done.returncode == 0 and found and os.access(found, os.X_OK) else None


def eligibility(
    install: Install,
    *,
    base_prefix: str,
    environ: Mapping[str, str] = os.environ,
    exists: Callable[[str], bool] = os.path.exists,
    writable: Callable[[str], bool] = lambda p: os.access(p, os.W_OK),
    find: Callable[[str], str | None] = find_tool,
    pipx_at: Callable[[str], tuple[int, ...] | None] = pipx_version,
    pipx_uv: Callable[[str], str | None] = bundled_uv,
    system: str = os.name,
    work: Path = Path("/"),
) -> Eligibility:
    """`work`: the folder the update runs in."""
    if system == "nt":  # an exec there is a new process: a service manager would take the old one for ended
        return Eligibility(None, "updating from the app is not supported on Windows: run the command")
    if install.kind == InstallKind.UNKNOWN:
        return Eligibility(None, "how muxtower was installed here is not known: run the command that matches it")
    other = not_its_own(install, base_prefix=base_prefix, environ=environ, exists=exists, writable=writable)
    if other is not None:
        return Eligibility(None, other.why)
    command = install.commands[0]
    if install.kind in (InstallKind.UV_TOOL, InstallKind.UV_PIP) or pipx_backend(Path(install.prefix)) == "uv":
        if (file := uv_elsewhere(work, environ)) is not None:
            why = f"uv's settings in {file} send what it installs to another folder ([pip] target or prefix)"
            return Eligibility(None, f"{why}: take that out, or run `{command}`")
    if install.kind == InstallKind.PIPX:
        pipx = find("pipx")
        if pipx is None:
            return Eligibility(None, f"pipx is not found by the daemon: run `{command}`")
        version = pipx_at(pipx)
        if version is None or version < PIPX_OLDEST:
            return Eligibility(None, f"pipx too old (1.0 or later updates it by itself): run `{command}`")
        if pipx_backend(Path(install.prefix)) != "uv" or pipx_uv(pipx):
            return Eligibility(pipx, None)
        uv = find("uv")  # pipx itself looks only on PATH: the run adds this one's folder there
        if uv is None:
            return Eligibility(None, f"pipx made muxtower's environment with uv, and uv is not found: run `{command}`")
        return Eligibility(pipx, None, uv=uv)
    if install.kind in (InstallKind.UV_TOOL, InstallKind.UV_PIP):
        uv = find("uv")
        if uv is None:
            return Eligibility(None, f"uv is not found by the daemon: run `{command}`")
        return Eligibility(uv, None)
    return Eligibility(None, None)  # pip: its own interpreter


def has_pip() -> bool:
    """Whether the environment this muxtower runs from has pip."""
    return importlib.util.find_spec("pip") is not None


def node_eligibility(install: Install, *, base_prefix: str, work: Path) -> tuple[Install, Eligibility]:
    """As `eligibility`, for a node: with the install to go by, whose kind is pip's where its own pip stands in."""
    found = eligibility(install, base_prefix=base_prefix, find=find_tool, pipx_at=pipx_version, work=work)
    if found.cannot is None or os.name == "nt":
        return install, found
    unknown = install.kind == InstallKind.UNKNOWN or (install.kind == InstallKind.UV_PIP and find_tool("uv") is None)
    if unknown and not_its_own(install, base_prefix=base_prefix) is None and has_pip():
        return replace(install, kind=InstallKind.PIP), Eligibility(None, None)
    return install, found
