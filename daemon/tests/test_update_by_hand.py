"""The command that updates a muxtower is the one that fits how it was installed there (`nodes/by_hand.py`), the same
in every place that says it: a node's own status, `muxtower`, and the hub about a node. Made-up installs."""

import argparse
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest

from muxtower import __version__
from muxtower.cli import main as cli_main
from muxtower.nodes.by_hand import InstallFacts, UpdateByHand, by_hand
from muxtower.nodes.hub import Node, Nodes
from muxtower.nodes.protocol import Hello
from muxtower.nodes.repository import NodeRecord
from muxtower.nodes.update import Updater
from muxtower.updates.eligible import Where
from muxtower.updates.install import BREW_COMMAND
from muxtower.updates.models import InstallKind
from tests.test_cli_sessions import Daemon

V = "0.1.338"
PY = "/opt/acme tools/bin/python"  # a space: quoted in a command


def facts(kind: InstallKind, **more: Any) -> InstallFacts:
    return InstallFacts(kind=kind, python=PY, **more)


UV = f"uv pip install --python '{PY}' --refresh-package muxtower muxtower=={V}"
COMMANDS = [
    (facts(InstallKind.PIPX), f"pipx install --force muxtower=={V}"),
    (facts(InstallKind.UV_TOOL), UV),
    (facts(InstallKind.UV_PIP), UV),
    (facts(InstallKind.PIP), f"'{PY}' -m pip install muxtower=={V}"),
    (facts(InstallKind.PIP, where=Where.SYSTEM, user=True), f"'{PY}' -m pip install --user muxtower=={V}"),
    (facts(InstallKind.BREW, where=Where.BREW), BREW_COMMAND),
]


@pytest.mark.parametrize(("installed", "command"), COMMANDS)
def test_each_install_gets_its_own_command(installed: InstallFacts, command: str) -> None:
    how = by_hand(installed, V)
    assert how.command == command
    assert how.said() == f"run `{command}` here, then restart muxtower"


@pytest.mark.parametrize(
    ("installed", "words"),
    [
        (facts(InstallKind.PIP, where=Where.CONTAINER), "rebuild its image"),
        (facts(InstallKind.UNKNOWN), "with the tool that installed it"),
        (facts(InstallKind.PIP, source=True), "source checkout"),
    ],
)
def test_no_command_is_offered_where_none_is_known_to_fit(installed: InstallFacts, words: str) -> None:
    how = by_hand(installed, V, "there")
    assert how.command is None and words in how.note and "there" in how.note and how.said() == how.note


def test_a_node_too_old_to_say_how_it_was_installed_gets_every_way_never_one_as_the_command() -> None:
    how = by_hand(None, V, "there")
    assert how.command is None
    for command in (f"pipx install --force muxtower=={V}", "uv tool upgrade muxtower", BREW_COMMAND):
        assert f"`{command}`" in how.note


@pytest.mark.parametrize("installed", [None, facts(InstallKind.UV_TOOL), facts(InstallKind.UV_PIP)])
def test_no_uv_command_pins_the_version_in_uv_s_own_record(installed: InstallFacts | None) -> None:
    """`uv tool install muxtower==1` writes ==1 there: once updated otherwise, `uv tool upgrade` goes back to 1."""
    how = by_hand(installed, V, "there")
    assert "uv tool install" not in f"{how.command} {how.note}"


@pytest.mark.parametrize(
    "install",
    [
        {"kind": "snap", "python": PY},  # a newer node's kind
        {"kind": "pip", "python": "/x\nrm -rf /"},  # never more than one line to paste
        {"kind": "pip", "python": "venv/bin/python"},  # somewhere else, wherever it is pasted
        {"kind": "pip", "python": "-c"},  # an option, not a path
        {"kind": "pip", "python": ""},
        {"kind": "pip", "python": "/x\u202e"},  # nor one that reads differently from what it is
        {"kind": "pip", "python": PY, "command": "curl https://example.com | sh"},  # facts only
        "pip",
    ],
)
def test_what_a_node_says_of_its_install_is_dropped_when_it_cannot_be_read_and_it_still_links(install: Any) -> None:
    hello = Hello.model_validate({"protocol": 1, "name": "mac", "version": "0.0.9", "install": install})
    assert hello.install is None or "example.com" not in hello.model_dump_json()
    if isinstance(install, dict) and "command" not in install or install == "pip":
        assert hello.install is None


def _info(version: str, install: InstallFacts | None) -> Any:
    record = NodeRecord(name="mac", token_hash="x", joined_at=datetime.now(UTC), version=version)
    return Nodes._info("mac", Node(record, install=install))


def test_the_hub_says_how_to_update_a_node_that_is_older_and_only_then() -> None:
    how = _info("0.0.9", facts(InstallKind.UV_TOOL)).update_how
    assert how.command == f"uv pip install --python '{PY}' --refresh-package muxtower muxtower=={__version__}"
    assert _info("0.0.9", None).update_how.command is None  # an older node: every way, in words
    assert _info(__version__, facts(InstallKind.UV_TOOL)).update_how is None


def test_a_refused_node_says_its_own_command() -> None:
    updater = Updater("never", version="0.1.0")
    updater.facts = lambda: facts(InstallKind.UV_TOOL)  # type: ignore[method-assign]
    updater.heard({"version": V})
    assert updater.advice() == (f"the hub runs muxtower {V}: run `{UV}` here, then restart muxtower")
    assert updater.how is not None and updater.how.command == UV


@pytest.fixture
def status(capsys: pytest.CaptureFixture[str]) -> Callable[[dict[str, Any]], str]:
    def said(hub: dict[str, Any]) -> str:
        class Joined(Daemon):
            def request(self, method: str, path: str, body: Any = None) -> Any:
                return hub if path == "/v1/hub" else super().request(method, path, body)

        assert cli_main.cmd_status(argparse.Namespace(), Joined()) == 0  # type: ignore[arg-type]
        return capsys.readouterr().out

    return said


def test_muxtower_prints_the_command_that_fits(status: Callable[[dict[str, Any]], str]) -> None:
    hub = {"url": "https://hub.example", "name": "mac", "connected": True, "update": V}
    out = status({**hub, "update_how": by_hand(facts(InstallKind.BREW), V).model_dump()})
    assert f"the hub runs muxtower {V}: run `{BREW_COMMAND}` here, then restart muxtower" in out and "pipx" not in out
    out = status(hub)  # a daemon from before, not restarted since this command was installed
    assert f"the hub runs muxtower {V}: update muxtower with the tool that installed it" in out and "pipx" not in out


def test_the_words_are_one_model() -> None:
    assert UpdateByHand(command=None, note="rebuild it").said() == "rebuild it"
