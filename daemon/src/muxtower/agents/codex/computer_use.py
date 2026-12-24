"""Opt-in macOS native Computer Use and logged-in Chrome support for Codex CLI sessions launched by muxtower.

Codex Desktop's bundled `unified-computer-use` plugin passes `--require-browser-access` to `node_repl`, which
requires the desktop app's per-turn Ed25519 approval pipe and fails inside standalone CLI sessions. Launching the
same signed `node_repl` directly as an MCP server (`mcp_servers.cua_repl`) without `--require-browser-access`
passes macOS code-signature peer auth for both `SkyComputerUseService` (native macOS apps) and the Chrome
extension (the user's logged-in Chrome browser), while leaving Codex Desktop and `~/.codex/config.toml` untouched.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import TYPE_CHECKING

from muxtower.agents.home import agent_home

if TYPE_CHECKING:
    from muxtower.runtimes.spec import RuntimeConfig

DEFAULT_APP_PATHS = (
    Path("/Applications/Codex.app"),
    Path.home() / "Applications" / "Codex.app",
)

PLUGIN_DISABLE_ARG = 'plugins."unified-computer-use@openai-bundled".enabled=false'

_TOOL_OVERRIDES = json.dumps(
    {
        "server_instructions": (
            "UI automation through cua_repl using the initialized cua API "
            "(logged-in Chrome browser and native macOS apps)."
        ),
        "tools": {
            "js": {
                "description": (
                    "Control native macOS apps and the user's logged-in Google Chrome browser through cua_repl.\n\n"
                    "On the first call (or after js_reset), run one entry-point call:\n"
                    "- `await cua.getState();` to list available macOS apps, Chrome browser, and open tabs\n"
                    '- `let tab = await cua.getTab({ url }, { browser: "chrome" });` '
                    'or `await cua.getTab(tabId, { browser: "chrome" });`\n'
                    '- `let tab = await cua.createBrowserTab("chrome", url, { sessionName: "Task" });`\n'
                    '- `let app = await cua.getApp("Example App");`\n'
                    "Use `nodeRepl.write(value)` for extra values and `await nodeRepl.emitImage(image)` for images."
                ),
                "field_descriptions": {
                    "code": "JavaScript to execute using the initialized cua_repl runtime.",
                    "title": "Short user-facing description of what this code block is doing.",
                },
            },
            "js_reset": {
                "description": (
                    "Reset the persistent cua_repl JavaScript session. "
                    "Does not close browser tabs or native apps."
                ),
            },
        },
    },
    separators=(",", ":"),
)


def find_app(override: str | None = None) -> Path | None:
    """Return the first Codex.app bundle containing `cua_node/bin/node_repl`, or None if absent."""
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override).expanduser())
    else:
        candidates.extend(DEFAULT_APP_PATHS)
    for app in candidates:
        node_repl = app / "Contents" / "Resources" / "cua_node" / "bin" / "node_repl"
        if node_repl.is_file() and os.access(node_repl, os.X_OK):
            return app
    return None


def _toml_inline_table(mapping: dict[str, object]) -> str:
    parts: list[str] = []
    for key, val in mapping.items():
        if isinstance(val, dict):
            rendered = _toml_inline_table(val)
        elif isinstance(val, bool):
            rendered = "true" if val else "false"
        elif isinstance(val, int):
            rendered = str(val)
        elif isinstance(val, list):
            rendered = "[" + ", ".join(json.dumps(str(v)) for v in val) + "]"
        else:
            rendered = json.dumps(str(val))
        parts.append(f"{key} = {rendered}")
    return "{" + ", ".join(parts) + "}"


def already_configured(args: list[str]) -> bool:
    """True when caller/default launch args already configure `mcp_servers.cua_repl`."""
    return any("mcp_servers.cua_repl" in arg for arg in args)


def launch_args(
    spec: RuntimeConfig,
    *,
    enabled: bool,
    app_path: str | None = None,
    codex_home: Path | None = None,
    platform: str | None = None,
) -> list[str]:
    """Build Codex CLI `-c` overrides enabling `cua_repl` on macOS when Codex.app is installed."""
    if not enabled or (platform or sys.platform) != "darwin":
        return []
    app = find_app(app_path)
    if app is None:
        return []
    resources = app / "Contents" / "Resources"
    node_repl = resources / "cua_node" / "bin" / "node_repl"
    node_bin = resources / "cua_node" / "bin" / "node"
    node_modules = resources / "cua_node" / "lib" / "node_modules"
    cli_bin = resources / "codex-cli" / "CodexCLI.app" / "Contents" / "MacOS" / "codex"
    if not (node_bin.is_file() and node_modules.is_dir()):
        return []

    home = codex_home or agent_home(spec)
    if home is None:
        return []
    sky_app = home / "computer-use" / "Codex Computer Use.app"
    surfaces = "browser,computer" if sky_app.exists() else "browser"

    env: dict[str, object] = {
        "NODE_REPL_NATIVE_PIPE_CONNECT_TIMEOUT_MS": "1000",
        "NODE_REPL_NODE_MODULE_DIRS": str(node_modules),
        "NODE_REPL_NODE_PATH": str(node_bin),
        "NODE_REPL_TRUSTED_CODE_PATHS": f"{home}:{node_modules}",
        "CODEX_HOME": str(home),
        "BROWSER_USE_AVAILABLE_BACKENDS": "chrome",
        "BROWSER_USE_TINYSKY_ENABLED": "1",
        "NODE_REPL_TRUSTED_SERVICES": '{"browser":"@oai/browser-desktop/service","sky":"@oai/sky/service"}',
        "NODE_REPL_LAZY_TRUSTED_WORKER": "0",
        "CUA_REPL_ENABLED_SURFACES": surfaces,
        "NODE_REPL_UNTRUSTED_ENV_ALLOWLIST": "CUA_REPL_ENABLED_SURFACES",
        "NODE_REPL_JS_BANNER": 'await import("@oai/cua/tinyskyAlt");\n',
        "NODE_REPL_TOOL_OVERRIDES": _TOOL_OVERRIDES,
    }
    if sky_app.exists():
        env["SKY_CUA_SERVICE_PATH"] = str(sky_app)
    if cli_bin.is_file():
        env["CODEX_CLI_PATH"] = str(cli_bin)

    server_table = _toml_inline_table(
        {
            "command": str(node_repl),
            "args": [],
            "cwd": str(home),
            "enabled": True,
            "startup_timeout_sec": 120,
            "env": env,
        }
    )
    return [
        "-c",
        PLUGIN_DISABLE_ARG,
        "-c",
        f"mcp_servers.cua_repl={server_table}",
    ]
