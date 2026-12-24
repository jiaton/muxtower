"""An agent's start_session with a model and an effort: the rules of the New session dialog (`sessions/launch.py`), on
this machine, on a node, and through a hub. Left empty, nothing is sent and nothing remembered is used."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict, Invalid, Unavailable
from muxtower.mcp.session_tools import StartArgs
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello
from muxtower.nodes.store import Joined
from tests.fakes import FakeTmux
from tests.test_resume_archived import AGENT, _transcript, claude  # noqa: F401 - claude: a fixture


def _argv(tmux: FakeTmux) -> list[str]:
    return list(list(tmux.panes.values())[-1].argv)


def _start(app: FastAPI, **given: Any) -> str:
    return str(app.state.mcp.tools["start_session"].run(StartArgs(**given)))


def _has(argv: list[str], *words: str) -> bool:
    n = len(words)
    return any(tuple(argv[i : i + n]) == words for i in range(len(argv) - n + 1))


@pytest.mark.parametrize(
    ("runtime", "picked", "said"),
    [
        ("claude-code", {"model": "opus", "effort": "high"}, ["--model", "opus", "--effort", "high"]),
        ("codex", {"effort": "xhigh"}, ["-c", "model_reasoning_effort=xhigh"]),
        ("opencode", {"model": "acme/large"}, ["--model", "acme/large"]),
        ("antigravity", {"model": "acme-large"}, ["--model", "acme-large"]),
    ],
)
def test_a_pick_reaches_the_agent_and_is_not_remembered_as_the_owners(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, runtime: str, picked: dict[str, str], said: list[str]
) -> None:
    prefs = app.state.sessions.launch_prefs
    before = prefs.get(runtime)
    assert _start(app, runtime=runtime, cwd=str(tmp_path), **picked).startswith("Started")
    assert _has(_argv(tmux), *said)
    assert prefs.get(runtime) == before


@pytest.mark.parametrize("empty", [{}, {"model": "", "effort": ""}, {"model": "agent", "effort": " "}])
def test_empty_is_the_agents_own_default_never_the_owners_last_pick(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, empty: dict[str, str]
) -> None:
    app.state.sessions.launch_prefs.save("claude-code", model="opus", effort="max")
    _start(app, cwd=str(tmp_path), **empty)
    assert not {"--model", "--effort", "opus", "max"} & set(_argv(tmux))


def test_empty_and_not_given_are_the_same_start_and_another_model_is_another(app: FastAPI, tmp_path: Path) -> None:
    assert _start(app, cwd=str(tmp_path)).startswith("Started")
    assert _start(app, cwd=str(tmp_path), model="", effort="agent").startswith("Already started")
    assert _start(app, cwd=str(tmp_path), model="opus").startswith("Started")


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        ({"runtime": "claude-code", "effort": "huge"}, "has no effort level 'huge' .it has: low"),
        ({"runtime": "opencode", "effort": "high"}, "opencode does not accept an effort level"),
        ({"runtime": "antigravity", "effort": "high"}, "antigravity does not accept an effort level"),
        ({"runtime": "claude-code", "model": "--print"}, "invalid model"),
    ],
)
def test_what_the_agent_does_not_take_is_refused_saying_why(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, asked: dict[str, str], why: str
) -> None:
    with pytest.raises(Invalid, match=why):
        _start(app, cwd=str(tmp_path), **asked)
    assert not tmux.panes


def test_one_set_by_the_launch_arguments_already_is_refused_and_left_empty_it_holds(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app(launch={"args": {"claude-code": ["--model", "haiku"]}})
    with pytest.raises(Invalid, match="already set its model"):
        _start(app, cwd=str(tmp_path), model="opus")
    assert not tmux.panes
    _start(app, cwd=str(tmp_path), effort="low")  # the other one is free
    assert _has(_argv(tmux), "--model", "haiku") and _has(_argv(tmux), "--effort", "low")


def test_a_conversation_resumed_by_its_own_id_takes_them(
    app: FastAPI,
    tmux: FakeTmux,
    tmp_path: Path,
    claude: Path,  # noqa: F811
) -> None:
    _transcript(claude, AGENT)
    _start(app, cwd=str(tmp_path), resume=AGENT, model="opus")
    assert _has(_argv(tmux), "--model", "opus") and _has(_argv(tmux), "--resume", AGENT)


def test_an_older_node_is_named_to_update_and_asked_for_nothing(app: FastAPI, tmp_path: Path) -> None:
    hub = app.state.nodes
    name, _ = hub.claim("old-box")
    asked: list[str] = []

    async def send(frame: str) -> None:
        asked.append(frame)

    async def hangup(_: int) -> None:
        pass

    async def run() -> None:
        hub.take(name, NodeLink(name, send, hangup), Hello(protocol=PROTOCOL, oldest=1, name=name, version="0.1.350"))
        for picked in ({"model": "opus"}, {"effort": "high"}):
            with pytest.raises(Conflict, match=f"Update the node {name}: .* model or effort"):
                await asyncio.to_thread(_start, app, machine=name, cwd=str(tmp_path), **picked)

    asyncio.run(run())
    assert asked == []


class _Asks:
    """The link's questions to the hub, kept, each answered at once."""

    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []

    async def call(self, _method: str, params: dict[str, Any], _timeout: float) -> dict[str, str]:
        self.asked.append(params["arguments"])
        return {"text": "Started web (s9) on nas in /srv."}


def _on_a_node(app: FastAPI, told: dict[str, Any], start: Callable[[], None]) -> list[dict[str, Any]]:
    """Runs `start` on a node linked to a hub that told it `told`; what the hub was asked to start."""
    hub, asks = app.state.hub, _Asks()
    hub.store.save(Joined(url="https://hub.example", name="mac", token="t"))

    async def run() -> None:
        hub._loop, hub.connected = asyncio.get_running_loop(), True
        hub._session = type("Session", (), {"asks": asks})()
        hub._told("hub", {"protocol": PROTOCOL, "accounts": True, **told})
        await asyncio.to_thread(start)

    asyncio.run(run())
    return asks.asked


def test_a_node_passes_them_to_a_hub_that_says_it_takes_them(app: FastAPI, tmux: FakeTmux) -> None:
    def start() -> None:
        assert "(s9) on nas" in _start(app, machine="nas", cwd="/srv", model="opus", effort="high")

    [asked] = _on_a_node(app, {"launch_prefs": True}, start)
    assert (asked["model"], asked["effort"]) == ("opus", "high") and not tmux.panes


def test_an_older_hub_never_drops_them_unsaid(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    def start() -> None:
        with pytest.raises(Unavailable, match="takes no model or effort: update the hub; nothing was started"):
            _start(app, machine="nas", cwd="/srv", model="opus")
        assert not tmux.panes
        _start(app, cwd=str(tmp_path), effort="high")  # on this machine: started here, with it
        assert _has(_argv(tmux), "--effort", "high")
        assert "(s9) on nas" in _start(app, machine="nas", cwd="/srv", model="")  # none given: through it as ever

    assert [a["model"] for a in _on_a_node(app, {}, start)] == [None]


def test_the_hub_tells_its_nodes_that_it_takes_them(app: FastAPI) -> None:
    from fastapi.testclient import TestClient

    _, token = app.state.nodes.claim("gpu-box")
    protocols = ["muxtower", f"bearer.{token}"]
    with TestClient(app).websocket_connect("/v1/nodes/link", subprotocols=protocols) as ws:
        told = json.loads(ws.receive_text())
    assert told["event"] == "hub" and told["data"]["launch_prefs"] is True
