"""A node updates only a muxtower in an environment of its own (`nodes/update.py`): in the system's Python (a
`--user` install too), Homebrew's keg, a container or an environment it may not write, it installs nothing, whatever
`[hub] update` says, and shows the command to run instead. Made-up installs; no installer is started."""

import logging
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.nodes.update import Policy, Updater
from muxtower.updates import eligible, install
from muxtower.updates.repository import SqliteRunStore
from muxtower.updates.runner import Runner
from muxtower.updates.runs import UpdateRuns

HUB = "0.1.338"


class Node:
    """Where this muxtower is installed, made up; what its updater ran."""

    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp, self.patch = tmp, monkeypatch
        self.ran: list[list[str]] = []
        monkeypatch.setattr(eligible, "CONTAINER_MARKS", ())  # these tests may run in a container themselves
        monkeypatch.delenv("container", raising=False)
        monkeypatch.setenv("UV_NO_CONFIG", "1")  # not this machine's own
        monkeypatch.setattr(sys, "base_prefix", "/usr")
        monkeypatch.setattr(install, "_installer", lambda: "pip")
        self.at(tmp / "venv")

    def at(self, prefix: Path) -> None:
        prefix.mkdir(parents=True, exist_ok=True)
        self.patch.setattr(sys, "prefix", str(prefix))
        self.patch.setattr(sys, "executable", str(prefix / "bin" / "python"))

    def updater(self, policy: Policy) -> Updater:
        updater = Updater(policy, version="0.1.0")
        updater.source = False

        def run(command: list[str], *_: Any) -> tuple[int, str]:
            self.ran.append(command)
            return 1, "ERROR: made up"  # its download: nothing goes on from there

        db = Database(self.tmp / "db.sqlite")
        db.migrate()
        updater.runs = UpdateRuns(
            updater.installed, SqliteRunStore(db), self.tmp / "update", lambda: None, AuditLog(db), Runner(run=run),
            installed="0.1.0", spawn=lambda work: work(),
        )  # fmt: skip
        return updater

    def fetched(self) -> list[str]:
        """The command of its download: after the dependency check."""
        return next(c for c in self.ran if "check" not in c)


@pytest.fixture
def node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Node:
    return Node(tmp_path, monkeypatch)


def system(node: Node) -> str:
    node.patch.setattr(sys, "base_prefix", sys.prefix)
    return f"`{sys.executable} -m pip install muxtower=={HUB}`"


def user(node: Node) -> str:
    system(node)
    site = node.tmp / "home" / "lib" / "python" / "site-packages"
    node.patch.setattr("site.getusersitepackages", lambda: str(site))
    node.patch.setattr("muxtower.__file__", str(site / "muxtower" / "__init__.py"))
    return f"`{sys.executable} -m pip install --user muxtower=={HUB}`"


def brew(node: Node) -> str:
    keg = node.tmp / "homebrew" / "Cellar" / "muxtower" / "0.1.0"
    node.at(keg / "libexec")
    (keg / "INSTALL_RECEIPT.json").write_text("{}")
    return f"`{install.BREW_COMMAND}` here, then restart"


def container(node: Node) -> str:
    mark = node.tmp / ".dockerenv"
    mark.write_text("")
    node.patch.setattr(eligible, "CONTAINER_MARKS", (str(mark),))
    return f"rebuild its image with muxtower {HUB} (`pip install muxtower=={HUB}` in the image)"


def read_only(node: Node) -> str:
    prefix, access = sys.prefix, os.access
    node.patch.setattr(os, "access", lambda path, mode: str(path) != prefix and access(path, mode))
    return f"`{sys.executable} -m pip install muxtower=={HUB}`"


def distribution(node: Node) -> str:
    """The system's package manager put it there: which command updates it is not known."""
    system(node)
    node.patch.setattr(install, "_installer", lambda: "")
    return f"install muxtower {HUB} with the tool that installed it"


@pytest.mark.parametrize("policy", ["incompatible", "always"])
@pytest.mark.parametrize("where", [system, user, brew, container, read_only, distribution])
def test_a_node_outside_an_environment_of_its_own_installs_nothing_and_shows_the_command(
    node: Node, where: Callable[[Node], str], policy: Policy, caplog: pytest.LogCaptureFixture
) -> None:
    command = where(node)
    updater = node.updater(policy)
    with caplog.at_level(logging.WARNING, logger="muxtower.update"):
        updater.hear({"version": HUB})
        assert updater.heard() is None and updater.refused() is None and not updater.follows
        updater.hear({"version": HUB})  # a link made again
        updater.install(HUB)  # nor when asked to all the same
    assert node.ran == []
    assert command in updater.advice() and "restart" in updater.advice()
    assert caplog.text.count(command) == (2 if policy == "always" else 1)  # once per version, and the refused install


@pytest.mark.parametrize("kind", ["venv", "pipx"])
def test_a_node_in_an_environment_of_its_own_still_updates_itself(node: Node, kind: str) -> None:
    if kind == "pipx":
        node.at(node.tmp / "pipx" / "venvs" / "muxtower")
        node.patch.setattr(eligible, "find_tool", lambda name, path=None: "/opt/bin/pipx")
        node.patch.setattr(eligible, "pipx_version", lambda _pipx: (1, 21, 4))
    updater = node.updater("incompatible")
    updater.hear({"version": HUB})
    assert updater.refused() == HUB
    updater.install(HUB)
    tool = [sys.executable, "-m", "pip"] if kind == "venv" else ["/opt/bin/pipx", "runpip", "muxtower"]
    assert node.fetched()[: len(tool) + 1] == [*tool, "download"] and node.fetched()[-1] == f"muxtower=={HUB}"


def _uv(node: Node, kind: str) -> None:
    if kind == "uv tool":
        node.at(node.tmp / "uv" / "tools" / "muxtower")
        (Path(sys.prefix) / "uv-receipt.toml").write_text("")
    else:
        node.patch.setattr(install, "_installer", lambda: "uv")


@pytest.mark.parametrize("kind", ["uv tool", "uv pip"])
def test_a_node_uv_installed_updates_itself_with_uv_as_its_environment_has_no_pip(node: Node, kind: str) -> None:
    _uv(node, kind)
    node.patch.setattr(eligible, "find_tool", lambda name, path=None: f"/opt/bin/{name}")
    updater = node.updater("always")
    updater.hear({"version": HUB})
    assert updater.heard() == HUB
    updater.install(HUB)
    # The environment's own interpreter: `uv tool install` would pin uv's record.
    command = node.fetched()
    assert command[:5] == ["/opt/bin/uv", "pip", "install", "--python", sys.executable]
    assert command[-1] == f"muxtower=={HUB}" and "--target" in command  # nothing in place before it is all there


@pytest.mark.parametrize("kind", ["uv tool", "uv pip"])
def test_a_node_uv_installed_that_finds_no_uv_says_the_command_and_waits_to_try_again(
    node: Node, kind: str, caplog: pytest.LogCaptureFixture
) -> None:
    _uv(node, kind)
    node.patch.setattr(eligible, "find_tool", lambda name, path=None: None)
    node.patch.setattr(eligible, "has_pip", lambda: False)
    updater = node.updater("always")
    updater.hear({"version": HUB})
    with caplog.at_level(logging.WARNING, logger="muxtower.update"):
        updater.install(HUB)
    assert node.ran == [] and updater.heard() is None
    assert "uv is not found" in caplog.text and updater.how is not None and f"`{updater.how.command}`" in caplog.text


def test_a_venv_uv_installed_into_that_has_pip_updates_with_it_when_uv_is_not_found(node: Node) -> None:
    """Made by `python -m venv`, muxtower put in by `uv pip`: it has pip, and always updated itself with it."""
    _uv(node, "uv pip")
    node.patch.setattr(eligible, "find_tool", lambda name, path=None: None)
    node.patch.setattr(eligible, "has_pip", lambda: True)
    updater = node.updater("always")
    updater.hear({"version": HUB})
    updater.install(HUB)
    assert node.fetched()[:4] == [sys.executable, "-m", "pip", "download"]


def test_whether_there_is_a_pip_is_read_from_this_environment(node: Node) -> None:
    asked: list[str] = []
    node.patch.setattr("importlib.util.find_spec", lambda name: asked.append(name))
    assert eligible.has_pip() is False and asked == ["pip"]
