"""A node follows its hub's version the way the hub updates itself (`updates/runs.py`): copied, checked, put back, and
tried again only as often as its last failure allows, also across a restart. Every command is a fake; the environment
is a folder in tmp_path."""

import asyncio
import logging
import sqlite3
import threading
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from muxtower.errors import Conflict, Unavailable
from muxtower.infra.audit import AuditLog
from muxtower.infra.db import Database
from muxtower.nodes.update import Updater
from muxtower.updates import eligible
from muxtower.updates.eligible import Eligibility, node_eligibility
from muxtower.updates.install import Install
from muxtower.updates.models import Failure, InstallKind, RunState, UpdateRun
from muxtower.updates.repository import SqliteRunStore
from muxtower.updates.runner import Runner
from muxtower.updates.runs import UpdateRuns
from tests.test_hub_update import NEW, OLD, WHEEL, Machine
from tests.test_update_check import Clock

NOT_LISTED = f"ERROR: No matching distribution found for muxtower=={NEW}\n" + "a long tail of pip's own words. " * 60


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "db.sqlite")
    database.migrate()
    return database


class Node:
    """A node on OLD whose hub runs NEW; `again` is its daemon started again."""

    def __init__(self, db: Database, tmp_path: Path) -> None:
        self.db, self.tmp_path = db, tmp_path
        self.machine, self.clock, self.restarts = Machine(tmp_path), Clock(), 0
        self.digests: Callable[[str], dict[str, str]] = self.machine.runner().digests
        self.belongs: str | None = None  # why it no longer follows that hub
        self.again()

    def again(self, installed: str = OLD) -> None:
        def restart() -> None:
            self.restarts += 1

        self.runs = UpdateRuns(
            self.machine.install, SqliteRunStore(self.db), self.tmp_path / "update", restart, AuditLog(self.db),
            Runner(run=lambda *a: self.machine.run(*a), digests=lambda v: self.digests(v)), installed=installed,
            clock=self.clock, spawn=lambda work: work(),
        )  # fmt: skip
        self.runs.settle()
        self.updater = Updater("always", version=installed)
        self.updater.source, self.updater.not_its_own = False, None
        self.updater.installed, self.updater.runs = self.machine.install, self.runs
        self.updater.eligible = lambda: (self.machine.install, Eligibility("/bin/pipx", None))
        self.updater.hear({"version": NEW})

    def follow(self) -> bool:
        """One look, as `_follow` does; whether it tried."""
        target = self.updater.heard()
        if target:
            self.updater.install(target, lambda: self.belongs)
        return target is not None

    def last(self) -> UpdateRun:
        run = self.runs.store.load()
        assert run is not None
        return run

    def gaps(self, tries: int, restarted: bool = False) -> list[float]:
        """Minutes between its next tries, looked for every half minute."""
        found, since = [], 0.0
        while len(found) < tries:
            self.clock.now += timedelta(seconds=30)
            since += 0.5
            if restarted:
                self.again()
            if self.follow():
                found.append(since)
                since = 0.0
        return found


@pytest.fixture
def node(db: Database, tmp_path: Path) -> Node:
    return Node(db, tmp_path)


def test_it_is_fetched_copied_checked_and_then_the_daemon_restarts(node: Node) -> None:
    assert node.follow()
    assert node.machine.ran == ["check", "fetch", "install", "verify", "cli", "check"]
    assert node.restarts == 1 and node.last().state == RunState.RESTARTING and node.last().by == "hub"
    node.again(installed=NEW)
    assert node.last().state == RunState.DONE and not node.follow()


def test_a_broken_release_is_put_back_and_tried_after_10_minutes_an_hour_then_daily(node: Node) -> None:
    node.machine.says = "0.0"  # what the new files say they are
    assert node.follow()
    assert node.machine.version() == OLD and node.restarts == 0
    assert (node.last().failure, node.last().rolled_back) == (Failure.BAD_RELEASE, True)
    assert node.gaps(4, restarted=True) == [10, 60, 24 * 60, 24 * 60]


def test_started_again_on_the_old_version_it_does_not_install_and_restart_for_ever(node: Node) -> None:
    node.follow()
    for _ in range(3):  # the new files are in, and yet the old version runs
        node.again()
        assert not node.follow()
    assert node.restarts == 1 and node.last().failure == Failure.BAD_RELEASE
    assert node.gaps(1) == [10] and node.restarts == 2


def test_not_on_the_index_is_told_from_the_whole_output_and_tried_at_1_2_and_4_minutes_then_every_10(
    node: Node, caplog: pytest.LogCaptureFixture
) -> None:
    node.machine.fail["fetch"] = (1, NOT_LISTED)
    with caplog.at_level(logging.INFO, logger="muxtower.update"):
        assert node.follow()
        assert node.last().failure == Failure.NOT_LISTED
        assert "No matching" not in str(node.last().error)  # cut off its shortened words: they cannot tell
        assert node.gaps(5) == [1, 2, 4, 10, 10]
    assert "not on the index yet (just released?): retry 1 of 3 in 1 min" in caplog.text
    assert "retry 3 of 3 in 4 min" in caplog.text and "trying again every 10 min" in caplog.text


def test_not_in_pypi_s_list_yet_is_the_same(node: Node) -> None:
    node.digests = lambda _v: {}
    node.follow()
    assert node.last().failure == Failure.NOT_LISTED and node.gaps(2) == [1, 2]


def test_a_failure_that_changed_nothing_is_tried_every_10_minutes(node: Node) -> None:
    node.machine.fail["fetch"] = (1, "ERROR: Connection refused")
    node.follow()
    assert node.last().failure == Failure.NOTHING_CHANGED and node.gaps(3) == [10, 10, 10]


def test_no_room_for_its_folder_changed_nothing_either(node: Node) -> None:
    node.runs.work_root.write_text("a file where the folder goes")  # mkdir fails, as on a full disk
    node.follow()
    assert node.last().failure == Failure.NOTHING_CHANGED and node.machine.ran == []


def test_a_bad_release_stays_one_when_the_network_was_gone_in_between(node: Node) -> None:
    node.machine.says = "0.0"
    node.follow()
    assert node.gaps(1) == [10]
    node.machine.fail["fetch"] = (1, "ERROR: Connection refused")
    assert node.gaps(1) == [60]
    del node.machine.fail["fetch"]
    assert node.gaps(2) == [10, 24 * 60]


def test_another_version_of_the_hub_starts_afresh(node: Node) -> None:
    node.machine.says = "0.0"
    node.follow()
    node.updater.hear({"version": "0.1.202"})
    assert node.updater.heard() == "0.1.202"


# --- the sha256 -----------------------------------------------------------------------------------------------------


def test_with_pypi_out_of_reach_a_node_goes_on_from_the_owner_s_index_and_says_so(
    node: Node, caplog: pytest.LogCaptureFixture
) -> None:
    def unreachable(_v: str) -> dict[str, str]:
        raise Unavailable("pypi.org: ConnectError")

    node.digests = unreachable
    assert node.follow() and node.restarts == 1
    assert "without checking its sha256" in caplog.text


def test_a_wrong_sha256_is_never_installed(node: Node) -> None:
    node.digests = lambda _v: {WHEEL: "0" * 64}
    node.follow()
    assert "install" not in node.machine.ran and node.last().failure == Failure.BAD_RELEASE


def test_a_release_pypi_does_not_know_is_not_listed_rather_than_out_of_reach() -> None:
    import httpx

    from muxtower.updates.client import ReleaseClient
    from muxtower.updates.releases import wheel_digests

    client = ReleaseClient(httpx.MockTransport(lambda _r: httpx.Response(404)))
    assert wheel_digests(client.release(NEW)) == {}
    with pytest.raises(Unavailable):
        ReleaseClient(httpx.MockTransport(lambda _r: httpx.Response(503))).release(NEW)


# --- whose node it is -----------------------------------------------------------------------------------------------


def test_a_node_that_left_its_hub_during_the_download_changes_nothing(node: Node) -> None:
    real = node.machine.run

    def run(argv: list[str], *rest: Any) -> tuple[int, str]:
        done = real(argv, *rest)
        if node.machine.ran[-1] == "fetch":
            node.belongs = "this computer left the hub that asked for it"
        return done

    node.machine.run = run  # type: ignore[method-assign]
    node.follow()
    assert node.machine.ran == ["check", "fetch"] and node.machine.version() == OLD and node.restarts == 0
    assert node.last().state == RunState.FAILED and "left the hub" in str(node.last().error)


def test_the_hub_s_button_and_the_node_are_one_run_at_a_time(node: Node) -> None:
    held: list[Callable[[], None]] = []
    node.runs.spawn = held.append
    assert node.follow()
    assert not node.follow() and node.updater.refused() is None  # it runs
    with pytest.raises(Conflict, match="already running"):
        node.runs.begin(node.updater.ask(NEW, lambda: None))
    assert "updating" in node.updater.advice() and NEW in node.updater.advice()
    held.pop()()
    assert node.restarts == 1


def test_a_failed_update_is_said_in_its_status(node: Node) -> None:
    assert node.updater.failed() is None
    node.machine.fail["install"] = (1, "ERROR: disk full")
    node.follow()
    assert "disk full" in str(node.updater.failed()) and "disk full" in node.updater.advice()
    assert f"muxtower=={NEW}" in node.updater.advice()  # and what to run


@pytest.mark.parametrize("version", [OLD, "0.1.199", "main"])
def test_never_the_same_or_an_older_version(node: Node, version: str) -> None:
    node.updater.hear({"version": version})
    assert not node.follow() and node.updater.refused() is None and node.machine.ran == []


def test_never_when_told_not_to_or_from_a_checkout(node: Node) -> None:
    node.updater.policy = "never"
    assert not node.follow() and node.updater.refused() is None
    node.updater.policy, node.updater.source = "always", True
    assert not node.follow() and node.updater.refused() is None and node.machine.ran == []


# --- with which tool ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "uv", "pip", "steps"),
    [
        (InstallKind.UNKNOWN, None, True, InstallKind.PIP),
        (InstallKind.UNKNOWN, None, False, None),
        (InstallKind.UV_PIP, None, True, InstallKind.PIP),
        (InstallKind.UV_PIP, None, False, None),
        (InstallKind.UV_PIP, "/bin/uv", True, InstallKind.UV_PIP),
        (InstallKind.UV_TOOL, None, True, None),
        (InstallKind.PIPX, None, True, None),  # pipx's record would not know
        (InstallKind.PIP, None, True, InstallKind.PIP),
    ],
)
def test_a_node_s_own_pip_stands_in_where_no_tool_is_known(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: InstallKind, uv: str | None, pip: bool,
    steps: InstallKind | None,
) -> None:  # fmt: skip
    monkeypatch.setattr(eligible, "CONTAINER_MARKS", ())
    monkeypatch.delenv("container", raising=False)
    monkeypatch.setenv("UV_NO_CONFIG", "1")
    monkeypatch.setattr(eligible, "find_tool", lambda name, path=None: uv if name == "uv" else None)
    monkeypatch.setattr(eligible, "has_pip", lambda: pip)
    install = Install(kind, ["the command"], prefix=str(tmp_path), python=f"{tmp_path}/bin/python")
    used, allowed = node_eligibility(install, base_prefix="/usr", work=tmp_path)
    assert (used.kind if allowed.cannot is None else None) == steps
    used, allowed = node_eligibility(install, base_prefix=str(tmp_path), work=tmp_path)  # the system's Python
    assert allowed.cannot is not None


@pytest.mark.parametrize(("version", "may"), [((1, 0, 0), True), ((1, 1, 0), True), ((0, 17, 0), False)])
def test_a_pipx_from_1_0_updates_it(tmp_path: Path, version: tuple[int, ...], may: bool) -> None:
    found = eligible.eligibility(
        Install(InstallKind.PIPX, ["pipx upgrade muxtower"], prefix=str(tmp_path), python="/p"), base_prefix="/usr",
        environ={}, exists=lambda _: False, find=lambda _n: "/bin/pipx", pipx_at=lambda _p: version,
    )  # fmt: skip
    assert (found.cannot is None) is may


def test_a_node_that_cannot_says_why_once_and_waits(node: Node, caplog: pytest.LogCaptureFixture) -> None:
    now = [0.0]
    node.updater.clock = lambda: now[0]
    node.updater.eligible = lambda: (node.machine.install, Eligibility(None, "pipx is not found by the daemon"))
    assert node.follow() and not node.follow()
    assert node.machine.ran == [] and caplog.text.count("pipx is not found") == 1
    now[0] += 600
    assert node.follow()  # it may have been installed since


def test_the_run_has_a_thread_of_its_own(node: Node) -> None:
    ran_on: list[str] = []
    real, over = node.machine.run, threading.Event()

    def run(argv: list[str], *rest: Any) -> tuple[int, str]:
        ran_on.append(threading.current_thread().name)
        return real(argv, *rest)

    node.machine.run = run  # type: ignore[method-assign]
    node.runs.spawn = UpdateRuns.in_a_thread
    node.runs.restart = over.set
    node.follow()
    assert over.wait(10) and set(ran_on) == {"update"}


# --- the database locked for longer than it is waited for -----------------------------------------------------------


def _locked(thing: Any, name: str, when: Callable[..., bool] = lambda *_: True, times: int = 1) -> list[int]:
    """That call fails so many times, as with a locked database; the times it did."""
    real, hits = getattr(thing, name), []

    def call(*args: Any) -> Any:
        if len(hits) < times and when(*args):
            hits.append(1)
            raise sqlite3.OperationalError("database is locked")
        return real(*args)

    setattr(thing, name, call)
    return hits


@pytest.mark.parametrize("state", [RunState.FETCHING, RunState.INSTALLING, RunState.VERIFYING, RunState.RESTARTING])
def test_a_phase_that_cannot_be_kept_does_not_stop_the_run(node: Node, state: RunState) -> None:
    saves: list[RunState] = []

    def when(run: UpdateRun) -> bool:
        saves.append(run.state)
        return len(saves) > 1 and run.state == state  # the first of all is `begin`'s: without it nothing starts

    hits = _locked(node.runs.store, "save", when)
    assert node.follow() and hits
    assert node.restarts == 1 and node.machine.version() == NEW
    node.again(installed=NEW)
    assert node.last().state == RunState.DONE


def test_a_failure_that_cannot_be_kept_counts_all_the_same_and_is_kept_later(node: Node) -> None:
    node.machine.says = "0.0"
    hits = _locked(node.runs.store, "save", lambda run: run.state == RunState.FAILED, times=3)
    assert node.follow()
    assert node.machine.version() == OLD and not node.runs.running and node.runs._over.is_set()
    assert "after installing" in str(node.updater.failed())
    assert node.gaps(2) == [10, 60] and len(hits) == 3
    assert node.last().state == RunState.FAILED and node.last().failures == {"bad_release": 3}


def test_a_failure_not_kept_never_replaces_the_run_after_it(node: Node) -> None:
    node.machine.says = "0.0"
    _locked(node.runs.store, "save", lambda run: run.state == RunState.FAILED, times=99)
    node.follow()
    node.clock.now += timedelta(minutes=10)
    held: list[Callable[[], None]] = []
    node.runs.spawn = held.append
    assert node.follow() and held
    now = node.runs.last()
    assert now is not None and now.state == RunState.FETCHING and now.failures == {"bad_release": 1}


def test_anything_unexpected_once_it_changes_puts_the_old_version_back(node: Node) -> None:
    real = node.machine.run

    def run(argv: list[str], *rest: Any) -> tuple[int, str]:
        done = real(argv, *rest)
        if node.machine.ran[-1] == "verify":
            raise RuntimeError("made up")
        return done

    node.machine.run = run  # type: ignore[method-assign]
    node.follow()
    assert node.machine.version() == OLD and node.restarts == 0 and not node.runs.running
    assert node.last().rolled_back and node.last().failure == Failure.BAD_RELEASE


@pytest.mark.parametrize("says", [NEW, "0.0"])
def test_an_audit_log_that_cannot_be_written_does_not_stop_it(node: Node, says: str) -> None:
    node.machine.says = says
    hits = _locked(node.runs.audit, "record", times=2)
    assert node.follow() and hits
    assert (node.restarts == 1) is (says == NEW) and node.runs.running is (says == NEW)
    assert node.runs._over.is_set()


def test_the_tidying_goes_on_after_a_failure(node: Node, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("muxtower.updates.runs.PRUNE_SECONDS", 0.01)
    tidied: list[int] = []

    def prune() -> None:
        tidied.append(1)
        raise sqlite3.OperationalError("database is locked")

    node.runs.prune = prune  # type: ignore[method-assign,assignment]
    with pytest.raises(TimeoutError):
        asyncio.run(asyncio.wait_for(node.runs.run_loop(), 0.3))
    assert len(tidied) > 1


def test_hearing_the_hub_s_version_reads_no_database(node: Node) -> None:
    from muxtower.updates.eligible import NotItsOwn, Where

    node.updater.not_its_own = NotItsOwn("a made-up reason", Where.SYSTEM)
    hits = _locked(node.runs.store, "load", times=99)  # on the event loop: it would wait there
    node.updater.hear({"version": "0.1.202"})
    assert hits == []
