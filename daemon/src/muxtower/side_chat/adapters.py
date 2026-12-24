"""Shipped side question adapters. Confinement is specific to the CLI releases each one was verified with."""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from muxtower.side_chat.settings import ProviderSettings

MAX_ANSWER = 24_000
REPLY = "reply.txt"
SYSTEM_PATH = "/usr/bin:/bin"
DISABLED = (
    "hooks",
    "apps",
    "plugins",
    "shell_snapshot",
    "skill_mcp_dependency_install",
    "view_image",
    "goals",
    "image_generation",
    "computer_use",
    "browser_use",
    "shell_tool",
    "multi_agent",
)
# How a machine reaches the network: without these a fork behind a company proxy cannot connect though its session
# can. A proxy's address may hold a password: never logged or shown.
NETWORK_ENV = (
    "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy",
    "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE",
)  # fmt: skip


class NotSignedIn(Exception):
    """The CLI ran and said it has no login."""


class Parent(Enum):
    """What the CLI is told to fork."""

    THREAD = "the agent's own id of the conversation"
    TRANSCRIPT = "the path of its transcript"


@dataclass(frozen=True)
class Place:
    """Where one question runs."""

    cwd: str  # new, empty, gone afterwards
    binary: str
    home_env: str  # the variable that names the login folder
    home: Path  # the login folder
    home_value: str | None  # that variable as the session had it; None: unset
    user_home: str
    env: Mapping[str, str]  # the daemon's own


@dataclass(frozen=True)
class ForkAdapter:
    version_args: tuple[str, ...]
    verified: str  # the version it needs, as told to the owner
    accepts: Callable[[str], bool]
    parent: Parent
    arguments: Callable[[str | None, str | None], list[str]]  # (parent, model)
    environment: Callable[[Place], dict[str, str]]
    answer: Callable[[Path, int, bytes], str]  # (cwd, exit code, output); ValueError: there is none
    note: str = ""  # added to the instructions
    # Variables that send the session's requests to another address. The fork is not given them, so it would go past
    # that address: refused while the daemon has one.
    address_env: tuple[str, ...] = ()
    # The agent's own settings files, which may name such an address, another provider or a key: refused then too.
    settings: ProviderSettings | None = None
    cost_note: bool = False  # `Capabilities.side_chat_cost_note`


def _bounded(answer: str) -> str:
    if not answer or len(answer) > MAX_ANSWER:
        raise ValueError
    return answer


CODEX = "codex-cli 0.177.3"


def _codex_exec(parent: str | None, _model: str | None) -> list[str]:
    args = ["exec", "-s", "read-only"]
    if parent:
        args.extend(["fork", parent])
    args.extend(
        [
            "--ephemeral",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--ignore-rules",
            "-c",
            'approval_policy="never"',
            "-c",
            'web_search="disabled"',
        ]
    )
    for feature in DISABLED:
        args.extend(["--disable", feature])
    return [*args, "-o", REPLY, "-"]


def _isolated_home(place: Place) -> dict[str, str]:
    return {
        "HOME": place.cwd,
        place.home_env: str(place.home),
        "PATH": SYSTEM_PATH,
        "LANG": "C.UTF-8",
        "CI": "1",
    }


def _reply_file(cwd: Path, code: int, _output: bytes) -> str:
    if code:
        raise ValueError
    with (cwd / REPLY).open("rb") as reply:
        return _bounded(reply.read(4 * MAX_ANSWER + 1).decode().strip())


OLDEST_PRINT = (2, 1, 358)
VERSION = re.compile(r"([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})(?: .*)?")


def _new_enough(version: str) -> bool:
    found = VERSION.fullmatch(version)
    return found is not None and tuple(int(n) for n in found.groups()) >= OLDEST_PRINT


def _claude_print(parent: str | None, model: str | None) -> list[str]:
    """No tools, servers, settings, hooks or plugins, and nothing saved. Both empty strings are real arguments. A fork
    goes on with its conversation's last model; a question without one is given it where known."""
    args = ["-p"]
    if parent:
        args.extend(["--resume", parent, "--fork-session"])
    elif model:
        args.extend(["--model", model])
    return [
        *args, "--no-session-persistence", "--tools", "", "--strict-mcp-config", "--setting-sources", "",
        "--safe-mode", "--output-format", "json",
    ]  # fmt: skip


def _own_login(place: Place) -> dict[str, str]:
    """The session's own login. The variable that names its folder is set only where the session had it: naming the
    default folder is not the same as leaving it unset (another settings file, on a Mac maybe another Keychain item).
    The CLI may be a script: its interpreter is looked for beside it first."""
    folders = dict.fromkeys([str(Path(place.binary).parent), str(Path(place.binary).resolve().parent)])
    env = {
        "HOME": place.user_home,
        "PATH": ":".join([*folders, SYSTEM_PATH]),
        "LANG": "C.UTF-8",
        "CI": "1",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }
    if place.home_value:
        env[place.home_env] = place.home_value
    return env | {name: place.env[name] for name in ("USER", *NETWORK_ENV) if place.env.get(name)}


def _printed(_cwd: Path, code: int, output: bytes) -> str:
    """The one JSON object it prints. `subtype` says "success" even when it is not signed in: `is_error` counts. With a
    failing exit it is read only to tell that it is not signed in, never for an answer."""
    said = json.loads(output)
    if not isinstance(said, dict):
        raise ValueError
    result = said.get("result")
    if said.get("is_error") is True and isinstance(result, str) and "Not logged in" in result:
        raise NotSignedIn
    turns = said.get("num_turns")
    if code or said.get("is_error") is not False or type(turns) is not int or turns != 1 or not isinstance(result, str):
        raise ValueError
    return _bounded(result.strip())


ADAPTERS = {
    "codex-exec": ForkAdapter(
        version_args=("--version",),
        verified=CODEX,
        accepts=lambda version: version == CODEX,
        parent=Parent.THREAD,
        arguments=_codex_exec,
        environment=_isolated_home,
        answer=_reply_file,
    ),
    "claude-print": ForkAdapter(
        version_args=("--version",),
        verified=f"Claude Code {'.'.join(map(str, OLDEST_PRINT))} or newer",
        accepts=_new_enough,
        parent=Parent.TRANSCRIPT,
        arguments=_claude_print,
        environment=_own_login,
        answer=_printed,
        note="The main session may still be working on its last request. A tool call shown as interrupted in the "
        "conversation may still be running there.",
        # By name: not every CLAUDE_CODE_USE_* is a provider.
        address_env=(
            "ANTHROPIC_BASE_URL",
            "ANTHROPIC_UNIX_SOCKET",
            "CLAUDE_CODE_USE_ANTHROPIC_AWS",
            "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
            "CLAUDE_CODE_USE_MANTLE",
            "CLAUDE_CODE_USE_GATEWAY",
            "CLAUDE_CODE_USE_GATEWAY_AUTH",
        ),
        settings=ProviderSettings(
            # settings.local.json also counts from the repository's root and its main worktree (2.1.358);
            # settings.json only from the session's own folder.
            files=(
                "{home}/settings.json",
                "{cwd}/.claude/settings.json",
                "{cwd}/.claude/settings.local.json",
                "{repo}/.claude/settings.local.json",
            ),
            env="env",
            keys=("apiKeyHelper",),
        ),
        cost_note=True,
    ),
}
