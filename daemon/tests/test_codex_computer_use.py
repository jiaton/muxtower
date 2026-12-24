"""Tests for opt-in macOS Codex CLI Computer Use (`agents/codex/computer_use.py`)."""

from pathlib import Path
import stat
import tomllib

from muxtower.agents.codex.computer_use import PLUGIN_DISABLE_ARG, launch_args
from muxtower.runtimes.spec import builtin_spec


def _make_fake_app(tmp_path: Path) -> Path:
    app = tmp_path / "Codex.app"
    res = app / "Contents" / "Resources"
    node_repl = res / "cua_node" / "bin" / "node_repl"
    node_bin = res / "cua_node" / "bin" / "node"
    node_modules = res / "cua_node" / "lib" / "node_modules"
    cli_bin = res / "codex-cli" / "CodexCLI.app" / "Contents" / "MacOS" / "codex"
    for path in (node_repl, node_bin, cli_bin):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n", encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    node_modules.mkdir(parents=True, exist_ok=True)
    return app


def test_disabled_or_non_darwin_returns_empty(tmp_path: Path) -> None:
    app = _make_fake_app(tmp_path)
    spec = builtin_spec("codex")
    assert launch_args(spec, enabled=False, app_path=str(app), codex_home=tmp_path, platform="darwin") == []
    assert launch_args(spec, enabled=True, app_path=str(app), codex_home=tmp_path, platform="linux") == []


def test_missing_app_returns_empty(tmp_path: Path) -> None:
    spec = builtin_spec("codex")
    assert launch_args(spec, enabled=True, app_path=str(tmp_path / "Missing.app"), codex_home=tmp_path, platform="darwin") == []


def test_generates_valid_toml_for_browser_and_computer(tmp_path: Path) -> None:
    app = _make_fake_app(tmp_path)
    codex_home = tmp_path / "home"
    sky_app = codex_home / "computer-use" / "Codex Computer Use.app"
    sky_app.mkdir(parents=True)
    spec = builtin_spec("codex")

    args = launch_args(spec, enabled=True, app_path=str(app), codex_home=codex_home, platform="darwin")
    assert args[0] == "-c"
    assert args[1] == PLUGIN_DISABLE_ARG
    assert args[2] == "-c"
    assert args[3].startswith("mcp_servers.cua_repl=")

    parsed = tomllib.loads(args[3])
    cfg = parsed["mcp_servers"]["cua_repl"]
    assert cfg["enabled"] is True
    assert cfg["command"].endswith("cua_node/bin/node_repl")
    assert cfg["cwd"] == str(codex_home)
    assert cfg["env"]["CUA_REPL_ENABLED_SURFACES"] == "browser,computer"
    assert cfg["env"]["SKY_CUA_SERVICE_PATH"] == str(sky_app)
    assert cfg["env"]["BROWSER_USE_AVAILABLE_BACKENDS"] == "chrome"


def test_browser_only_when_sky_app_absent(tmp_path: Path) -> None:
    app = _make_fake_app(tmp_path)
    codex_home = tmp_path / "home"
    codex_home.mkdir()
    spec = builtin_spec("codex")

    args = launch_args(spec, enabled=True, app_path=str(app), codex_home=codex_home, platform="darwin")
    parsed = tomllib.loads(args[3])
    env = parsed["mcp_servers"]["cua_repl"]["env"]
    assert env["CUA_REPL_ENABLED_SURFACES"] == "browser"
    assert "SKY_CUA_SERVICE_PATH" not in env
