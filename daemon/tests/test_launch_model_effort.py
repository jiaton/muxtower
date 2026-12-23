"""The model and effort the owner picks for a session: sent only when picked, remembered, and through a hub's node."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.config import Settings
from muxtower.errors import Invalid
from muxtower.infra.db import Database
from muxtower.mcp.session_tools import StartArgs
from muxtower.nodes.api import NodeApi
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello
from muxtower.nodes.source import NodeOutdated
from muxtower.runtimes.models import RuntimeInfo
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.interrupted import launch_options
from muxtower.sessions.launch import launch_args
from muxtower.sessions.launch_prefs import LaunchPrefsStore
from muxtower.sessions.models import CreateSession
from muxtower.sources.codex.ports import Message
from muxtower.sources.codex.service import CodexSource
from muxtower.sources.codex.store import FileThreadStore
from muxtower.terminal.images import ImageDrop
from tests.fakes import FakeTmux

RUNTIMES = load_runtimes(None)
PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def _full_disk(*_: object, **__: object) -> None:
    raise OSError("disk full")


def _client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tmux: FakeTmux | None = None
) -> tuple[TestClient, str, FakeTmux]:
    monkeypatch.setenv("HOME", str(tmp_path))
    fake = tmux or FakeTmux()
    settings = Settings(state_dir=tmp_path / "state", config_dir=tmp_path / "config")
    app = create_app(settings, tmux=fake, run_loops=False)
    token = app.state.tokens.create("owner-browser")[1]
    return TestClient(app), token, fake


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _command_argv(tmux: FakeTmux) -> list[str]:
    """Returns the last launched pane's agent argv."""
    assert tmux.panes, "no tmux pane was launched"
    last = list(tmux.panes.values())[-1]
    return list(last.argv)


class TestLaunchArgsAllRuntimes:
    @pytest.mark.parametrize(
        ("runtime_name", "model", "effort", "expected_subseq"),
        [
            ("claude-code", "opus", "high", ["--model", "opus", "--effort", "high"]),
            ("codex", "gpt-5.4", "xhigh", ["--model", "gpt-5.4", "-c", "model_reasoning_effort=xhigh"]),
            ("antigravity", "gemini-4-neon-high", None, ["--model", "gemini-4-neon-high"]),
            ("opencode", "anthropic/claude-sonnet-4-5", None, ["--model", "anthropic/claude-sonnet-4-5"]),
        ],
    )
    def test_emits_runtime_specific_flags_and_preserves_for_recovery(
        self, runtime_name: str, model: str, effort: str | None, expected_subseq: list[str]
    ) -> None:
        config = RUNTIMES[runtime_name].config
        built = launch_args(config, "agent", [], [], model=model, effort=effort)
        assert built == expected_subseq
        # Recovery (`launch_options`) must keep every model & effort flag/value pair.
        assert launch_options(built, config) == expected_subseq

    @pytest.mark.parametrize("runtime_name", ["claude-code", "codex", "antigravity", "opencode"])
    def test_agent_default_adds_no_flags(self, runtime_name: str) -> None:
        config = RUNTIMES[runtime_name].config
        assert launch_args(config, "agent", [], [], model="", effort="") == []
        assert launch_args(config, "agent", [], [], model="agent", effort="agent") == []
        assert launch_args(config, "agent", [], [], model=None, effort=None) == []

    @pytest.mark.parametrize(
        ("runtime_name", "own"),
        [
            ("claude-code", ["--model", "haiku", "--effort=low", "--verbose"]),
            ("codex", ["-m", "o3", "-c", "model_reasoning_effort=low", "-c", "sandbox=off"]),
        ],
    )
    def test_the_owner_s_own_arguments_are_never_taken_out(self, runtime_name: str, own: list[str]) -> None:
        config = RUNTIMES[runtime_name].config
        assert launch_args(config, "agent", own, []) == own
        assert launch_args(config, "agent", own, [], model="", effort="") == own
        for defaults, extra in ((own, []), ([], own)):  # a pick beside them: refused, neither dropped nor doubled
            with pytest.raises(Invalid, match="already set its model"):
                launch_args(config, "agent", defaults, extra, model="opus")
            with pytest.raises(Invalid, match="already set its effort"):
                launch_args(config, "agent", defaults, extra, effort="high")

    @pytest.mark.parametrize(
        "own", [["--model=o3"], ["-mo3"], ["-c", "model=o3"], ["--config=model=o3"], ["-cmodel=o3"], ["-c=model=o3"]]
    )
    def test_a_model_is_known_in_each_way_codex_takes_it(self, own: list[str]) -> None:
        config = RUNTIMES["codex"].config
        with pytest.raises(Invalid, match="already set its model"):
            launch_args(config, "agent", own, [], model="gpt-5.4")
        assert launch_args(config, "agent", own, [], effort="high") == [*own, "-c", "model_reasoning_effort=high"]

    @pytest.mark.parametrize("runtime_name", ["antigravity", "opencode"])
    def test_no_effort_where_the_cli_is_not_known_to_take_one(self, runtime_name: str) -> None:
        with pytest.raises(Invalid, match="does not accept an effort"):
            launch_args(RUNTIMES[runtime_name].config, "agent", [], [], effort="high")

    def test_arguments_without_their_placeholder_are_dropped_and_the_runtime_stays(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        (tmp_path / "claude-code.toml").write_text(
            'name = "claude-code"\nbinary = "claude"\nmodel_args = ["--model"]\neffort_args = ["--effort"]\n'
        )
        config = load_runtimes(tmp_path)["claude-code"].config
        assert (config.model_args, config.effort_args) == ([], [])
        assert "ignoring model_args" in caplog.text and "ignoring effort_args" in caplog.text

    def test_rejects_invalid_model_and_effort(self) -> None:
        claude = RUNTIMES["claude-code"].config
        for bad in (
            "--dangerously-skip-permissions",
            "-m",
            "opus high",
            "opus\nhi",
            "opus\x1b[31m",
            "op\u200bus",
            "opus\x9b",
        ):
            with pytest.raises(Invalid):
                launch_args(claude, "agent", [], [], model=bad)
        with pytest.raises(Invalid, match="effort level"):
            launch_args(claude, "agent", [], [], effort="turbo")


class TestLaunchPrefsPersistenceAndApi:
    def test_store_roundtrip_and_partial_updates(self, tmp_path: Path) -> None:
        db = Database(tmp_path / "state.db")
        db.migrate()
        store = LaunchPrefsStore(db)
        assert store.get("claude-code").model == ""
        store.save("claude-code", model="opus", effort="high")
        assert store.get("claude-code").model == "opus"
        assert store.get("claude-code").effort == "high"
        # Updating only effort preserves model.
        store.save("claude-code", effort="medium")
        assert store.get("claude-code").model == "opus"
        assert store.get("claude-code").effort == "medium"
        # Resetting back to agent default clears cleanly.
        store.save("claude-code", model="", effort="")
        assert store.get("claude-code").model == ""
        assert store.get("claude-code").effort == ""

    def test_owner_create_remembers_per_runtime_and_cli_does_not_overwrite(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        work = tmp_path / "work"
        work.mkdir()
        client, token, fake = _client(tmp_path, monkeypatch)

        # Start Claude Code with opus + high
        res = client.post(
            "/v1/sessions",
            json={"runtime": "claude-code", "cwd": str(work), "model": "opus", "effort": "high"},
            headers=_auth(token),
        )
        assert res.status_code == 201, res.text
        argv = _command_argv(fake)
        assert "--model" in argv and argv[argv.index("--model") + 1] == "opus"
        assert "--effort" in argv and argv[argv.index("--effort") + 1] == "high"

        # Start Codex with gpt-5.4 + xhigh
        res2 = client.post(
            "/v1/sessions",
            json={"runtime": "codex", "cwd": str(work), "model": "gpt-5.4", "effort": "xhigh"},
            headers=_auth(token),
        )
        assert res2.status_code == 201, res2.text
        argv2 = _command_argv(fake)
        assert "--model" in argv2 and argv2[argv2.index("--model") + 1] == "gpt-5.4"
        assert "model_reasoning_effort=xhigh" in argv2

        # GET /v1/runtimes reflects each runtime's own remembered defaults and nothing for one never picked for
        by_name = {r["name"]: r for r in client.get("/v1/runtimes", headers=_auth(token)).json()}
        assert by_name["claude-code"]["default_model"] == "opus"
        assert by_name["claude-code"]["default_effort"] == "high"
        assert by_name["claude-code"]["supports_model"] is True
        assert by_name["codex"]["default_model"] == "gpt-5.4"
        assert by_name["codex"]["default_effort"] == "xhigh"
        assert by_name["antigravity"]["default_model"] is None and by_name["antigravity"]["effort_levels"] == []

        # CLI token (`muxtower run`) must NOT overwrite the owner's remembered defaults
        cli_token = (tmp_path / "state" / "cli-token").read_text(encoding="utf-8").strip()
        res_cli = client.post(
            "/v1/sessions",
            json={"runtime": "claude-code", "cwd": str(work), "model": "haiku", "effort": "low"},
            headers=_auth(cli_token),
        )
        assert res_cli.status_code == 201
        by_name_after_cli = {r["name"]: r for r in client.get("/v1/runtimes", headers=_auth(token)).json()}
        assert by_name_after_cli["claude-code"]["default_model"] == "opus"
        assert by_name_after_cli["claude-code"]["default_effort"] == "high"

        # Put back to the agent's default: forgotten, and nothing is sent
        res_reset = client.post(
            "/v1/sessions",
            json={"runtime": "claude-code", "cwd": str(work), "model": "", "effort": ""},
            headers=_auth(token),
        )
        assert res_reset.status_code == 201
        by_name_after_reset = {r["name"]: r for r in client.get("/v1/runtimes", headers=_auth(token)).json()}
        assert by_name_after_reset["claude-code"]["default_model"] is None
        assert by_name_after_reset["claude-code"]["default_effort"] is None
        argv = _command_argv(fake)
        assert "--model" not in argv and "--effort" not in argv

    def test_a_remembered_pick_is_never_added_to_a_request_that_does_not_say_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, token, fake = _client(tmp_path, monkeypatch)
        client.app.state.sessions.launch_prefs.save("claude-code", model="opus", effort="high")  # type: ignore[attr-defined]
        res = client.post("/v1/sessions", json={"runtime": "claude-code", "cwd": str(tmp_path)}, headers=_auth(token))
        assert res.status_code == 201, res.text
        argv = _command_argv(fake)
        assert "--model" not in argv and "--effort" not in argv
        kept = client.app.state.sessions.launch_prefs.get("claude-code")  # type: ignore[attr-defined]
        assert (kept.model, kept.effort) == ("opus", "high")

    def test_what_launch_args_set_is_said_so_none_is_picked_beside_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, token, _ = _client(tmp_path, monkeypatch)
        client.app.state.sessions.launch_defaults = lambda name: (  # type: ignore[attr-defined]
            "agent", {"claude-code": ["--model", "haiku"], "codex": ["-cmodel_reasoning_effort=low"]}.get(name, []),
        )  # fmt: skip
        by_name = {r["name"]: r for r in client.get("/v1/runtimes", headers=_auth(token)).json()}
        assert {name: r["args_set"] for name, r in by_name.items() if r["args_set"]} == {
            "claude-code": ["model"],
            "codex": ["effort"],
        }
        assert by_name["codex"]["model_options"] == ["-m", "--model", "model"]

    @pytest.mark.parametrize("pictures", [False, True])
    def test_a_pick_that_cannot_be_kept_never_fails_the_start(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, pictures: bool
    ) -> None:
        client, token, fake = _client(tmp_path, monkeypatch)
        state = client.app.state  # type: ignore[attr-defined]
        monkeypatch.setattr(state.sessions.launch_prefs, "save", _full_disk)
        held: list[tuple[str, str | None]] = []
        monkeypatch.setattr(state.directory, "hold_first", lambda sid, body: held.append((sid, body.text)))
        body = {"runtime": "claude-code", "cwd": str(tmp_path), "model": "opus", "prompt": "Plan the launch"}
        if pictures:
            body["images"] = [{"media_type": "image/png", "data": PNG}]
        res = client.post("/v1/sessions", json=body, headers=_auth(token))
        assert res.status_code == 201, res.text
        assert [s["id"] for s in client.get("/v1/sessions", headers=_auth(token)).json()] == [res.json()["id"]]
        assert held == ([(res.json()["id"], "Plan the launch")] if pictures else [])
        assert ("Plan the launch" in _command_argv(fake)[-1]) is not pictures
        assert "could not remember the model and effort" in caplog.text

    def test_a_headless_start_whose_pick_cannot_be_kept_still_sends_its_first_message(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, _, _ = _client(tmp_path, monkeypatch)
        state = client.app.state  # type: ignore[attr-defined]
        monkeypatch.setattr(state.sessions.launch_prefs, "save", _full_disk)
        sent: list[tuple[str, str | None]] = []
        started = SimpleNamespace(id="thr-1")
        starter = SimpleNamespace(runtime="codex", takes_images=False, start=lambda *_, **__: started)
        monkeypatch.setitem(state.launcher.starters, "codex", starter)
        monkeypatch.setattr(state.directory, "send_input", lambda sid, body: sent.append((sid, body.text)))
        monkeypatch.setattr(state.directory, "get", lambda sid: started)
        request = CreateSession(
            runtime="codex", cwd=str(tmp_path), headless=True, model="gpt-5.4", effort="high", prompt="Plan the launch"
        )
        assert state.launcher.create(request, remember_prefs=True) is started
        assert sent == [("thr-1", "Plan the launch")]

    def test_headless_codex_gets_its_effort_with_the_first_turn(self, tmp_path: Path) -> None:
        calls: list[tuple[str, dict[str, Any]]] = []

        class FakeCodexPort:
            def ensure(self) -> bool:
                return True

            def request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
                calls.append((method, params))
                if method == "thread/start":
                    return {"thread": {"id": "thr-1", "cwd": params["cwd"], "status": {"type": "idle"}}}
                return {}

            def respond(self, request_id: int | str, result: Any) -> None:
                pass

            def next_message(self, timeout: float) -> Message | None:
                return None

            def close(self) -> None:
                pass

        source = CodexSource(
            FakeCodexPort(), FileThreadStore(tmp_path / "threads.json"), ImageDrop(tmp_path / "images")
        )
        started = source.start(str(tmp_path), "headless-test", model="gpt-5.4", effort="high")
        assert started.id == "thr-1"
        assert calls[0] == (
            "thread/start",
            {
                "cwd": str(tmp_path),
                "approvalPolicy": "on-request",
                "sandbox": "workspace-write",
                "model": "gpt-5.4",
            },
        )
        source.send_text("thr-1", "Plan the launch")
        source.send_text("thr-1", "And the party")
        turns = [params for method, params in calls if method == "turn/start"]
        assert [t.get("effort") for t in turns] == ["high", None]  # it holds for the turns after it


def test_an_agent_s_start_session_takes_no_model_or_effort() -> None:
    fields = StartArgs.model_json_schema()["properties"]
    assert "prompt" in fields and not {"model", "effort"} & set(fields)


class TestHubNodeLaunchPrefs:
    def test_node_create_forwards_model_effort_and_updates_node_runtimes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import asyncio

        monkeypatch.setenv("HOME", str(tmp_path))
        hub_settings = Settings(state_dir=tmp_path / "hub-state", config_dir=tmp_path / "hub-config")
        hub_app = create_app(hub_settings, tmux=FakeTmux(), run_loops=False)
        node_tmux = FakeTmux()
        node_settings = Settings(state_dir=tmp_path / "node-state", config_dir=tmp_path / "node-config")
        node_app = create_app(node_settings, tmux=node_tmux, run_loops=False)
        node_work = tmp_path / "node-work"
        node_work.mkdir()

        node_api = NodeApi(
            node_app.state.directory,
            node_app.state.launcher,
            node_app.state.archiver,
            node_app.state.placements,
            node_app.state.audit,
            node_app.state.monitor.processes,
        )
        hub = hub_app.state.nodes
        name, _ = hub.claim("gpu-box")
        seen_create: list[dict[str, Any]] = []

        async def run() -> None:
            async def send(frame: str) -> None:
                req = json.loads(frame)
                if req["method"] == "create":
                    seen_create.append(req["params"])
                result = await asyncio.to_thread(node_api.handle, req["method"], req["params"])
                link.answered({"id": req["id"], "result": result})

            async def hangup(_: int) -> None:
                pass

            link = NodeLink(name, send, hangup)
            hello = Hello(
                protocol=PROTOCOL,
                oldest=1,
                name=name,
                version="0.1.361",
                runtimes=node_app.state.launcher.runtimes(),
                launch_prefs=True,
            )
            hub.take(name, link, hello)

            created = await asyncio.to_thread(
                hub_app.state.launcher.create,
                CreateSession(runtime="claude-code", node=name, cwd=str(node_work), model="opus", effort="xhigh"),
                remember_prefs=True,
            )
            assert created.node == name

            with monkeypatch.context() as m:  # neither side can keep the pick: the session runs all the same
                m.setattr(hub, "remember_launch_prefs", _full_disk)
                m.setattr(node_app.state.sessions.launch_prefs, "save", _full_disk)
                again = CreateSession(
                    runtime="claude-code", node=name, cwd=str(node_work), model="haiku", prompt="Plan the launch"
                )
                other = await asyncio.to_thread(hub_app.state.launcher.create, again, remember_prefs=True)
                assert other.node == name and other.id != created.id
                assert "Plan the launch" in _command_argv(node_tmux)[-1]
                seen_create.pop()
                node_tmux.panes.popitem()

        asyncio.run(run())
        assert seen_create and seen_create[0]["remember_prefs"] is True
        assert seen_create[0]["request"]["model"] == "opus"
        assert seen_create[0]["request"]["effort"] == "xhigh"
        argv = _command_argv(node_tmux)
        assert "--model" in argv and argv[argv.index("--model") + 1] == "opus"
        assert "--effort" in argv and argv[argv.index("--effort") + 1] == "xhigh"

        # Node persisted launch_prefs in its own DB
        node_pref = node_app.state.sessions.launch_prefs.get("claude-code")
        assert node_pref.model == "opus"
        assert node_pref.effort == "xhigh"

        # Hub immediately advertises updated default_model / default_effort for gpu-box
        gpu = next(n for n in hub.infos() if n.name == name)
        claude_rt = next(r for r in gpu.runtimes if r.name == "claude-code")
        assert claude_rt.default_model == "opus"
        assert claude_rt.default_effort == "xhigh"

    def test_an_older_node_is_named_for_a_pick_and_starts_without_one(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import asyncio

        monkeypatch.setenv("HOME", str(tmp_path))
        hub_settings = Settings(state_dir=tmp_path / "hub-state", config_dir=tmp_path / "hub-config")
        hub_app = create_app(hub_settings, tmux=FakeTmux(), run_loops=False)
        node_settings = Settings(state_dir=tmp_path / "node-state", config_dir=tmp_path / "node-config")
        node_app = create_app(node_settings, tmux=FakeTmux(), run_loops=False)
        node_work = tmp_path / "node-work"
        node_work.mkdir()

        hub = hub_app.state.nodes
        name, _ = hub.claim("old-box")
        seen_params: list[dict[str, Any]] = []

        async def run() -> None:
            async def send(frame: str) -> None:
                req = json.loads(frame)
                seen_params.append(req["params"])
                parsed = CreateSession.model_validate(req["params"]["request"])
                created = await asyncio.to_thread(node_app.state.launcher.create, parsed)
                link.answered({"id": req["id"], "result": created.model_dump(mode="json")})

            async def hangup(_: int) -> None:
                pass

            link = NodeLink(name, send, hangup)
            legacy_hello = Hello(
                protocol=PROTOCOL,
                oldest=1,
                name=name,
                version="0.1.350",
                runtimes=[
                    RuntimeInfo(
                        name="claude-code", label="Claude Code", binary="claude", available=True, has_hooks=True
                    )
                ],
                launch_prefs=False,
            )
            hub.take(name, link, legacy_hello)
            create = hub_app.state.launcher.create
            for pick in ({"model": "opus"}, {"effort": "high"}):
                picked = CreateSession(runtime="claude-code", node=name, cwd=str(node_work), **pick)
                with pytest.raises(NodeOutdated, match=f"Update the node {name}: .* model or effort"):
                    await asyncio.to_thread(create, picked, remember_prefs=True)
            assert seen_params == []
            plain = CreateSession(runtime="claude-code", node=name, cwd=str(node_work))
            await asyncio.to_thread(create, plain, remember_prefs=True)

        asyncio.run(run())
        assert "remember_prefs" not in seen_params[0]
        assert "model" not in seen_params[0]["request"]
        assert "effort" not in seen_params[0]["request"]
