"""Only the legacy pipx cache switch may be suppressed, inside the rollback window."""

import json
import os
from collections.abc import Mapping
from pathlib import Path

import pytest

from muxtower.updates import pipx_cache, putback
from muxtower.updates.models import Failure
from muxtower.updates.runner import Runner
from muxtower.updates.steps import plan
from tests.test_hub_update import NEW, OLD, Machine


def _record(**fields: object) -> bytes:
    main = {
        "package": "muxtower",
        "package_or_url": "muxtower",
        "package_version": OLD,
        "pinned": False,
        "pip_args": ["--no-cache-dir"],
        **fields,
    }
    return json.dumps({"backend": "uv", "main_package": main}).encode()


@pytest.mark.parametrize(
    "fields",
    [
        {"package": "other"},
        {"package_version": NEW},
        {"package_or_url": "other"},
        {"package_or_url": f"muxtower=={NEW}"},
        {"pinned": True},
        {"pip_args": ["--no-cache-dir", "--pre"]},
        {"pip_args": []},
    ],
)
def test_other_records_stay_as_they_are(tmp_path: Path, fields: dict[str, object]) -> None:
    path = tmp_path / "pipx_metadata.json"
    before = _record(**fields)
    path.write_bytes(before)
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / path.name).write_bytes(before)
    assert pipx_cache.prepare(path, OLD, snapshot) is None
    assert path.read_bytes() == before


@pytest.mark.parametrize("change", ["symlink", "hardlink", "readonly", "pinned", "args", "after marker"])
def test_unsafe_or_changed_record_leaves_the_environment_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    machine = Machine(tmp_path)
    monkeypatch.setattr("muxtower.updates.runner.__version__", OLD)
    path = machine.prefix / "pipx_metadata.json"
    outside = tmp_path / "outside"
    outside.write_bytes(_record())
    path.unlink()
    if change == "symlink":
        path.symlink_to(outside)
    elif change == "hardlink":
        path.hardlink_to(outside)
    else:
        path.write_bytes(_record())
    if change == "readonly":
        path.chmod(0o444)
    inode = path.lstat().st_ino
    expected = _record()
    if change == "after marker":
        changing = putback.changing

        def changed(work: Path) -> None:
            nonlocal expected
            changing(work)
            expected = _record(extra="private")
            path.write_bytes(expected)

        monkeypatch.setattr(putback, "changing", changed)

    def unwanted() -> None:
        nonlocal expected
        if change in ("pinned", "args"):
            expected = _record(pinned=True) if change == "pinned" else _record(pip_args=["private"])
            path.write_bytes(expected)

    commands = []

    def run(argv: list[str], extra: Mapping[str, str], timeout: float, cwd: Path) -> tuple[int, str]:
        commands.append(argv)
        return 0, ""

    steps = plan(machine.install, "/bin/pipx", NEW, machine.work, environ={})
    outcome = Runner(run=run).perform(machine.install, steps, NEW, machine.work, lambda _: None, unwanted=unwanted)
    assert outcome.failure == Failure.NOTHING_CHANGED and not outcome.rolled_back
    assert outcome.error and "private" not in outcome.error
    assert steps.install not in commands and putback.pointed(machine.prefix) is None
    assert path.lstat().st_ino == inode and path.read_bytes() == expected
    assert outside.read_bytes() == _record()


@pytest.mark.parametrize("cut", ["crash", "stop", "unexpected record"])
def test_interrupted_after_suppression_restores_the_whole_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    machine = Machine(tmp_path)
    monkeypatch.setattr("muxtower.updates.runner.__version__", OLD)
    path = machine.prefix / "pipx_metadata.json"
    before = _record(package_or_url=f"muxtower=={OLD}")
    path.write_bytes(before)
    path.chmod(0o600)
    seen = []

    def run(argv: list[str], extra: Mapping[str, str], timeout: float, cwd: Path) -> tuple[int, str]:
        if "upgrade" in argv:
            seen.append(json.loads(path.read_bytes())["main_package"]["pip_args"])
            assert runner.changing() and putback.pointed(machine.prefix) == machine.work
            assert path.stat().st_mode & 0o777 == 0o600
            if cut == "crash":
                raise SystemExit
            if cut == "stop":
                runner.stop()
                return 1, "stopped"
            path.write_bytes(_record(package_version=NEW, pip_args=["private"]))
        return 0, ""

    runner = Runner(run=run)
    if cut == "crash":
        with pytest.raises(SystemExit):
            machine.perform(runner)
        execs: list[list[str]] = []
        putback.at_start(["muxtower", "serve"], os.fspath(machine.prefix), exec_=execs.append)
        assert len(execs) == 1
    else:
        outcome, _ = machine.perform(runner)
        assert outcome.rolled_back and outcome.error and "private" not in outcome.error
    assert seen == [[]] and path.read_bytes() == before and putback.pointed(machine.prefix) is None
