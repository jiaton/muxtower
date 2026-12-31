"""A node keeps to its hub's version (`nodes/update.py`): over a real link, with the install from PyPI
and the restart faked. When it tries again: `tests/test_node_self_update.py`."""

import contextlib
import hashlib
import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower import __version__
from muxtower.app import create_app
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.nodes import client as client_module
from muxtower.nodes.by_hand import by_hand
from muxtower.nodes.protocol import OLDEST, PROTOCOL, Hello, agree
from muxtower.nodes.update import Policy
from muxtower.updates.eligible import Eligibility, NotItsOwn, Where
from muxtower.updates.install import Install
from muxtower.updates.models import InstallKind, RunState
from muxtower.updates.runner import Runner
from muxtower.updates.versions import newer, not_on_index
from tests.fakes import FakeTmux
from tests.integration.test_node_link import Running, _free_port, _settings, _until, hub  # noqa: F401 - a fixture
from tests.test_hub_update import NEW, OLD, Machine


class Node:
    def __init__(self, tmp_path: Path, policy: Policy, protocol: int, oldest: int | None = None) -> None:
        self.app = create_app(_settings(tmp_path, "mac", _free_port()), tmux=FakeTmux(), run_loops=False)
        client = self.app.state.hub
        client.hello = lambda: Hello(protocol=protocol, oldest=oldest, name="mac", version="0.0.9")
        self.machine = Machine(tmp_path / "machine")
        self.machine.says = self.machine.cli_says = __version__
        self.restarted = threading.Event()
        runs, updater = self.app.state.hub_installer, client.updater
        assert updater.runs is runs  # the one the app's button uses
        runs.install, runs.restart, runs.installed = self.machine.install, self.restarted.set, "0.0.9"
        wheel = f"muxtower-{__version__}-py3-none-any.whl"

        def run(argv: list[str], extra: Mapping[str, str], timeout: float, cwd: Path) -> tuple[int, str]:
            done = self.machine.run(argv, extra, timeout, cwd)
            for made in (cwd / "wheels").glob("*.whl"):
                made.rename(made.with_name(wheel))
            return done

        runs.runner = Runner(run=run, digests=lambda _v: {wheel: hashlib.sha256(self.machine.wheel).hexdigest()})
        record = self.machine.prefix / "pipx_metadata.json"
        self.machine.install = replace(self.machine.install, kind=InstallKind.PIP)  # no pipx record to keep
        record.unlink()
        updater.policy, updater.version, updater.source = policy, "0.0.9", False
        updater.installed = Install(InstallKind.PIPX, [], python="/opt/venvs/muxtower/bin/python")
        updater.not_its_own = None  # these tests may run in a container or a system Python themselves
        updater.eligible = lambda: (self.machine.install, Eligibility(None, None))


def _join(hub_app: FastAPI, hub_url: str, node: FastAPI) -> None:
    node.state.hub.join(hub_url, hub_app.state.pairing.create_code(CLI_TOKEN_NAME).code)


def test_a_node_the_hub_refuses_installs_the_hub_s_version(hub: tuple[FastAPI, str], tmp_path: Path) -> None:  # noqa: F811
    hub_app, hub_url = hub
    node = Node(tmp_path, "incompatible", PROTOCOL + 1)
    link = Running(node.app.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node.app)
        assert node.restarted.wait(10)
        assert node.machine.ran == ["check", "fetch", "install", "verify", "cli", "check"]
        assert _until(lambda: node.app.state.hub.status().error) == (
            f"the hub runs muxtower {__version__}: updating to it now"
        )
    finally:
        link.stop()


def test_a_refused_node_in_a_container_installs_nothing_and_its_status_says_what_to_do(
    hub: tuple[FastAPI, str],  # noqa: F811
    tmp_path: Path,
) -> None:
    hub_app, hub_url = hub
    node = Node(tmp_path, "incompatible", PROTOCOL + 1)
    node.app.state.hub.updater.not_its_own = NotItsOwn(Where.CONTAINER, "in a container")
    link = Running(node.app.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node.app)
        error = _until(lambda: node.app.state.hub.status().error)
        assert "rebuild its image" in error and f"pip install muxtower=={__version__}" in error
        assert node.machine.ran == [] and not node.restarted.is_set()
    finally:
        link.stop()


def test_an_older_node_is_told_and_follows_only_when_it_always_does(
    hub: tuple[FastAPI, str],  # noqa: F811
    tmp_path: Path,
) -> None:
    hub_app, hub_url = hub
    node = Node(tmp_path, "incompatible", PROTOCOL)
    updater = node.app.state.hub.updater
    node.app.state.hub.hello = lambda: Hello(protocol=PROTOCOL, name="mac", version="0.0.9", install=updater.facts())
    link = Running(node.app.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node.app)
        status = _until(lambda: (s := node.app.state.hub.status()).connected and s.hub_version and s)
        assert status.update == __version__ and node.machine.ran == []
        [info] = hub_app.state.nodes.infos()
        assert (info.version, info.update) == ("0.0.9", __version__)
        assert info.update_how == by_hand(updater.facts(), __version__, "there")  # as its hello said it was installed
        assert info.update_how.command == status.update_how.command == f"pipx install --force muxtower=={__version__}"
    finally:
        link.stop()

    always = Node(tmp_path / "always", "always", PROTOCOL)
    link = Running(always.app.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, always.app)
        assert always.restarted.wait(10) and always.machine.version() == NEW  # what the made-up wheel holds
    finally:
        link.stop()


def test_a_refused_node_reconnects_while_it_updates_and_starts_nothing_twice(
    hub: tuple[FastAPI, str],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(client_module, "MAX_BACKOFF_SECONDS", 0.2)
    hub_app, hub_url = hub
    node, go_on, refusals = Node(tmp_path, "incompatible", PROTOCOL + 1), threading.Event(), []
    real, refused = node.machine.run, node.app.state.hub.updater.refused

    def run(argv: list[str], *rest: Any) -> tuple[int, str]:
        done = real(argv, *rest)
        if node.machine.ran[-1] == "fetch":
            go_on.wait(20)
        return done

    def asked() -> str | None:
        refusals.append(refused())
        return refusals[-1]

    node.machine.run = run  # type: ignore[method-assign]
    node.app.state.hub.updater.refused = asked
    link = Running(node.app.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node.app)
        assert _until(lambda: len(refusals) >= 3)  # refused again and again meanwhile
        assert refusals[1:] == [None] * (len(refusals) - 1)
        # Cleared as it links again, said again a moment after each refusal.
        assert _until(lambda: "updating to it now" in str(node.app.state.hub.status().error))
        go_on.set()
        assert node.restarted.wait(10) and node.machine.ran.count("fetch") == 1
    finally:
        go_on.set()
        link.stop()


def test_a_broken_release_is_put_back_and_the_node_stays_linked_and_says_why(
    hub: tuple[FastAPI, str],  # noqa: F811
    tmp_path: Path,
) -> None:
    hub_app, hub_url = hub
    node = Node(tmp_path, "always", PROTOCOL)
    node.machine.says = "0.0"
    link = Running(node.app.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node.app)
        why = _until(lambda: node.app.state.hub.status().update_error)
        assert "after installing" in why and node.app.state.hub.status().connected
        assert node.machine.version() == OLD and not node.restarted.is_set()
    finally:
        link.stop()


def test_a_link_that_drops_does_not_stop_the_update(hub: tuple[FastAPI, str], tmp_path: Path) -> None:  # noqa: F811
    hub_app, hub_url = hub
    node, fetching, go_on = Node(tmp_path, "always", PROTOCOL), threading.Event(), threading.Event()
    real = node.machine.run

    def run(argv: list[str], *rest: Any) -> tuple[int, str]:
        done = real(argv, *rest)
        if node.machine.ran[-1] == "fetch":
            fetching.set()
            go_on.wait(20)
        return done

    node.machine.run = run  # type: ignore[method-assign]
    link = Running(node.app.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node.app)
        assert fetching.wait(10)
        [linked] = [n for n in hub_app.state.nodes.all().values() if n.link is not None]
        dropped = linked.link
        hub_app.state.nodes.loop.call_soon_threadsafe(dropped.close)  # the hub's own loop: this thread has none
        assert _until(lambda: linked.link is not dropped)  # while it still fetches
        go_on.set()
        assert node.restarted.wait(10) and node.machine.ran.count("fetch") == 1
    finally:
        go_on.set()
        link.stop()


def test_a_node_that_leaves_during_the_download_installs_nothing(
    hub: tuple[FastAPI, str],  # noqa: F811
    tmp_path: Path,
) -> None:
    hub_app, hub_url = hub
    node = Node(tmp_path, "always", PROTOCOL)
    real = node.machine.run

    def run(argv: list[str], *rest: Any) -> tuple[int, str]:
        done = real(argv, *rest)
        if node.machine.ran[-1] == "fetch":
            node.app.state.hub.leave()
        return done

    node.machine.run = run  # type: ignore[method-assign]
    link = Running(node.app.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node.app)
        last = _until(lambda: (r := node.app.state.hub_installer.store.load()) and r.state == RunState.FAILED and r)
        assert "left the hub" in last.error and node.machine.ran == ["check", "fetch"]
        assert node.machine.version() == OLD and not node.restarted.is_set()
    finally:
        link.stop()


@pytest.mark.parametrize("call", ["load", "save"])
@pytest.mark.parametrize(("policy", "ahead"), [("incompatible", 1), ("always", 0)])
def test_a_database_locked_once_ends_neither_the_link_nor_the_following(
    hub: tuple[FastAPI, str],  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    policy: Policy,
    ahead: int,
    call: str,
) -> None:
    monkeypatch.setattr(client_module, "MAX_BACKOFF_SECONDS", 0.2)
    monkeypatch.setattr(client_module, "FOLLOW_SECONDS", 0.2)
    hub_app, hub_url = hub
    node, hits = Node(tmp_path, policy, PROTOCOL + ahead), []
    store = node.app.state.hub_installer.store
    real = getattr(store, call)

    def locked(*args: Any) -> Any:
        if not hits and threading.current_thread() is not threading.main_thread():
            hits.append(1)
            raise sqlite3.OperationalError("database is locked")
        return real(*args)

    setattr(store, call, locked)
    link = Running(node.app.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node.app)
        assert node.restarted.wait(6) and hits  # tried again, and done
        assert link.task is not None and not link.task.done()
    finally:
        with contextlib.suppress(sqlite3.OperationalError):
            link.stop()


def test_a_newer_node_that_still_speaks_the_hub_s_protocol_links(
    hub: tuple[FastAPI, str],  # noqa: F811
    tmp_path: Path,
) -> None:
    hub_app, hub_url = hub
    node = Node(tmp_path, "incompatible", PROTOCOL + 1, oldest=PROTOCOL)
    link = Running(node.app.state.hub.run_loop())
    try:
        _join(hub_app, hub_url, node.app)
        assert _until(lambda: node.app.state.hub.status().connected)
        assert node.machine.ran == [] and node.app.state.hub.status().error is None
    finally:
        link.stop()


def test_a_link_speaks_the_older_side_s_protocol_while_both_still_speak_it() -> None:
    assert agree(PROTOCOL, None) == PROTOCOL
    assert agree(PROTOCOL + 1, PROTOCOL) == PROTOCOL  # a newer node talks down
    assert agree(PROTOCOL + 1, None) is None  # one that no longer speaks this hub's protocol
    assert agree(OLDEST, None) == OLDEST  # an older node, in a protocol this hub still speaks
    assert agree(OLDEST - 1, None) is None  # older than this hub still speaks


def test_versions_compare_as_releases() -> None:
    assert newer("0.1.0", "0.1.0.dev0") and newer("0.10.0", "0.9.9") and newer("1.0.0rc1", "1.0.0b2")
    assert not newer("1.0", "1.0.0") and not newer("0.1.0", "0.2.0")
    assert not newer("main", "0.1.0") and not newer("0.1.0", None)


# What pip (and pipx, which passes it on) and uv say when the index does not list the version yet.
PIP_NOT_YET = (
    "ERROR: Could not find a version that satisfies the requirement muxtower==0.1.339 (from versions: 0.1.337, "
    "0.1.338)\nERROR: No matching distribution found for muxtower==0.1.339\n"
)
UV_NOT_YET = "  × No solution found when resolving dependencies:\n  ╰─▶ Because there is no version of muxtower==0.1.339 and you require muxtower==0.1.339, we can conclude that your requirements are unsatisfiable.\n"  # noqa: E501


def test_not_on_the_index_is_told_from_pip_s_and_uv_s_words_alone() -> None:
    assert not_on_index(PIP_NOT_YET, "0.1.339") and not_on_index(UV_NOT_YET, "0.1.339")
    assert not not_on_index(PIP_NOT_YET, "0.1.33")  # another version's
    assert not not_on_index(PIP_NOT_YET, "0.1.3")
    assert not_on_index("No matching distribution found for muxtower==0.1.34 ", "0.1.34")
    assert not not_on_index("No matching distribution found for muxtower==0.1.341", "0.1.34")  # a longer one
    assert not not_on_index("No matching distribution found for muxtower==0.1.34.post1", "0.1.34")
    assert not not_on_index("No matching distribution found for muxtower==0.1.34rc1", "0.1.34")
    assert not_on_index(PIP_NOT_YET.upper(), "0.1.339")  # case-folded
    assert not not_on_index("ERROR: No matching distribution found for pydantic>=9", "0.1.339")  # a dependency's
    assert not not_on_index("ERROR: Could not install packages due to an OSError", "0.1.339")
