"""The permission modes' flags against the agent CLI installed here: whether it still takes them. Asked for only
(`MUXTOWER_TEST_AGENT_CLIS=1`): it runs the real CLI, though never as an agent: it reads its flags for a harmless
subcommand, in a home of its own, signed in to nothing."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from muxtower.runtimes.spec import load_runtimes
from muxtower.runtimes.version import at_least, version_of
from muxtower.sessions.launch import launch_args

pytestmark = pytest.mark.skipif(
    os.environ.get("MUXTOWER_TEST_AGENT_CLIS") != "1", reason="runs the agent CLIs here: MUXTOWER_TEST_AGENT_CLIS=1"
)
RUNTIMES = load_runtimes(None)
HARMLESS = {"codex": ["login", "status"]}  # a subcommand that reads the flags and the config, and starts nothing
MODES = [(name, mode.id) for name in HARMLESS for mode in RUNTIMES[name].config.permission_modes]


@pytest.mark.parametrize(("name", "mode"), MODES)
def test_its_cli_takes_a_modes_flags_unless_said_gone(name: str, mode: str, tmp_path: Path) -> None:
    config = RUNTIMES[name].config
    binary = shutil.which(config.binary)
    if binary is None:
        pytest.skip(f"{config.binary} is not installed")
    installed = version_of(binary, config.version_args)
    assert installed is not None and config.account_home_env is not None
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), config.account_home_env: str(tmp_path / "account")}
    (tmp_path / "account").mkdir()
    argv = [binary, *launch_args(config, mode, [], []), *HARMLESS[name]]
    done = subprocess.run(  # noqa: S603
        argv, env=env, cwd=tmp_path, capture_output=True, text=True, timeout=30, check=False
    )
    gone_in = next(m.gone_in for m in config.permission_modes if m.id == mode)
    refused = done.returncode == 2 and "error:" in done.stderr  # its argument parser's own exit
    assert refused is (gone_in is not None and at_least(installed, gone_in)), f"{installed}: {done.stderr}"
