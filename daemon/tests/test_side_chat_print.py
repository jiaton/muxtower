"""Side questions through a print-mode fork: a made-up `claude` in a temporary home, never the real one."""

import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from muxtower.errors import Unavailable
from muxtower.infra import procfs
from muxtower.runtimes.spec import builtin_spec
from muxtower.side_chat import cli

SPEC = builtin_spec("claude-code")
FAKE = """
import json,os,signal,subprocess,sys,time
from pathlib import Path
at=Path(sys.argv[0]).resolve().parent
if sys.argv[1:] == ['--version']:
    print((at/'version').read_text())
    raise SystemExit()
text=sys.stdin.read()
case=(at/'case').read_text()
seen={'argv':sys.argv[1:],'env':dict(os.environ),'stdin':text,'cwd':os.getcwd(),'files':os.listdir('.')}
(at/'observed').write_text(json.dumps(seen))
if case in ('polite','stubborn'):
    child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    def stop(*_):
        (at/'asked').write_text('SIGTERM')
        if case=='polite':
            raise SystemExit(1)
    signal.signal(signal.SIGTERM,stop)
    (at/'pids').write_text(json.dumps([os.getpid(),child.pid]))
    while True:
        time.sleep(0.05)
print('private diagnostic',file=sys.stderr)
print((at/'out').read_text())
raise SystemExit(int((at/'code').read_text()))
"""
GOOD: dict[str, Any] = {
    "type": "result", "subtype": "success", "is_error": False, "num_turns": 1, "result": "public answer"
}  # fmt: skip
KEPT_OUT = ("MUXTOWER_SESSION_ID", "MUXTOWER_TOKEN", "TMUX", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
            "ANTHROPIC_BASE_URL", "CLAUDE_CODE_OAUTH_TOKEN")  # fmt: skip


class Fake:
    def __init__(self, root: Path) -> None:
        self.bin = root / "real"
        self.home = root / "home"
        self.login = self.home / ".claude"
        self.transcript = self.login / "projects" / "-made-up" / f"{uuid4()}.jsonl"

    def set(self, out: object = GOOD, code: int = 0, case: str = "", version: str = "2.1.358 (Claude Code)") -> None:
        (self.bin / "out").write_text(out if isinstance(out, str) else json.dumps(out))
        (self.bin / "code").write_text(str(code))
        (self.bin / "case").write_text(case)
        (self.bin / "version").write_text(version)

    def ask(self, runner: cli.CliSideChatRunner | None = None, fork: bool = True, **more: Any) -> str:
        runner = runner or cli.CliSideChatRunner("box")
        return runner.ask(SPEC, self.login, str(self.transcript) if fork else None, "--why\nMore", **more)

    @property
    def seen(self) -> dict[str, Any]:
        found: dict[str, Any] = json.loads((self.bin / "observed").read_text())
        return found

    @property
    def asked(self) -> bool:
        return (self.bin / "observed").exists()


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    made = Fake(tmp_path)
    made.bin.mkdir()
    made.transcript.parent.mkdir(parents=True)
    made.transcript.write_text('{"made":"up"}\n')
    program = made.bin / "claude"
    program.write_text(f"#!{sys.executable}\n{FAKE}")
    program.chmod(0o700)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "claude").symlink_to(program)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setenv("HOME", str(made.home))
    monkeypatch.setenv("USER", "someone")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    for name in cli.NETWORK_ENV:
        monkeypatch.delenv(name, raising=False)
    for name in KEPT_OUT:
        monkeypatch.setenv(name, "excluded")
    made.set()
    return made


def _gone(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except FileNotFoundError:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False


def _until(done: Any, seconds: float = 10) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if done():
            return True
        time.sleep(0.02)
    return False


def test_a_fork_command(fake: Fake) -> None:
    before = fake.transcript.read_bytes()
    assert fake.ask() == "public answer"
    assert fake.seen["argv"] == [
        "-p", "--resume", str(fake.transcript), "--fork-session", "--no-session-persistence", "--tools", "",
        "--strict-mcp-config", "--setting-sources", "", "--safe-mode", "--output-format", "json",
    ]  # fmt: skip
    assert fake.seen["stdin"] == "--why\nMore" and fake.seen["files"] == []
    assert not Path(fake.seen["cwd"]).exists() and fake.transcript.read_bytes() == before


def test_an_excerpt_command(fake: Fake) -> None:
    fake.ask(fork=False, model="made-up-model")
    argv = fake.seen["argv"]
    assert "--resume" not in argv and "--fork-session" not in argv
    assert argv[argv.index("--model") + 1] == "made-up-model"
    fake.ask(fork=False)
    assert "--model" not in fake.seen["argv"]


def test_environment_of_a_default_login(fake: Fake, tmp_path: Path) -> None:
    fake.ask()
    env = fake.seen["env"]
    for name in ("LC_CTYPE", "PWD", "SHLVL", "_", "__CF_USER_TEXT_ENCODING"):
        env.pop(name, None)  # the interpreter's or the shell's own
    assert env == {
        "HOME": str(fake.home), "USER": "someone", "LANG": "C.UTF-8", "CI": "1",
        "PATH": f"{tmp_path / 'bin'}:{fake.bin}:/usr/bin:/bin",
        "DISABLE_AUTOUPDATER": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }  # fmt: skip


def test_environment_of_an_account(fake: Fake) -> None:
    fake.ask(home_value=str(fake.login))
    assert fake.seen["env"]["CLAUDE_CONFIG_DIR"] == str(fake.login)
    assert fake.seen["env"]["HOME"] == str(fake.home) and "excluded" not in fake.seen["env"].values()


def test_the_way_out_is_passed_on(
    fake: Fake, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    for name in cli.NETWORK_ENV:
        monkeypatch.setenv(name, f"secret-{name}")
    fake.ask()
    assert {n: fake.seen["env"][n] for n in cli.NETWORK_ENV} == {n: f"secret-{n}" for n in cli.NETWORK_ENV}
    fake.set(out="broken", code=1)
    with pytest.raises(Unavailable) as failure:
        fake.ask()
    assert "secret-" not in str(failure.value) + caplog.text


def test_a_script_finds_its_interpreter_beside_it(fake: Fake, tmp_path: Path) -> None:
    program = fake.bin / "claude"
    program.write_text(f"#!/usr/bin/env made-up-node\n{FAKE}")
    (tmp_path / "bin" / "made-up-node").symlink_to(sys.executable)
    assert fake.ask() == "public answer"


@pytest.mark.parametrize(
    "version", ["2.1.358 (Claude Code)", "2.1.359 (Claude Code)", "2.1.1000 (Claude Code)", "3.0.0"]
)
def test_new_enough(fake: Fake, version: str) -> None:
    fake.set(version=version)
    assert fake.ask() == "public answer"


@pytest.mark.parametrize("version", ["2.1.357 (Claude Code)", "2.0.999", "1.9.9", "", "latest", "2.1", "v2.1.358x"])
def test_too_old_or_unreadable(fake: Fake, version: str) -> None:
    fake.set(version=version)
    with pytest.raises(Unavailable, match=r"2\.1\.358 or newer"):
        fake.ask()
    assert not fake.asked


@pytest.mark.parametrize(
    ("out", "code"),
    [
        (GOOD | {"is_error": True, "result": "private detail"}, 0),
        (GOOD | {"is_error": None}, 0),
        (GOOD, 1),
        (GOOD | {"num_turns": 2}, 0),
        (GOOD | {"num_turns": True}, 0),
        (GOOD | {"result": "  "}, 0),
        (GOOD | {"result": 5}, 0),
        (GOOD | {"result": "x" * 24001}, 0),
        ([GOOD], 0),
        ("not JSON", 0),
        ("", 0),
        (GOOD | {"is_error": True, "result": "Prompt is too long"}, 1),
    ],
)
def test_no_answer(fake: Fake, out: object, code: int) -> None:
    fake.set(out=out, code=code)
    with pytest.raises(Unavailable) as failure:
        fake.ask()
    assert str(failure.value) == "The side question did not finish. Nothing was retried."


@pytest.mark.parametrize("code", [0, 1])
def test_not_signed_in(fake: Fake, code: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli.sys, "platform", "linux")
    fake.set(out=GOOD | {"is_error": True, "result": "Not logged in · Please run /login"}, code=code)
    with pytest.raises(Unavailable, match=r"^Claude Code isn't signed in on box\.$"):
        fake.ask()


def test_a_mac_whose_login_cannot_be_read(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    """Signed in, as its own file says, yet the fork is not: the Keychain was not readable."""
    monkeypatch.setattr(cli.sys, "platform", "darwin")
    fake.set(out=GOOD | {"is_error": True, "result": "Not logged in"}, code=1)
    with pytest.raises(Unavailable, match="isn't signed in on box"):
        fake.ask()
    (fake.home / ".claude.json").write_text('{"oauthAccount":{"emailAddress":"someone@example.com"}}')
    with pytest.raises(Unavailable, match="couldn't read Claude Code's login on this Mac"):
        fake.ask()


@pytest.mark.parametrize("case", ["polite", "stubborn"])
def test_a_timeout_asks_before_it_kills(fake: Fake, case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    fake.set(case=case)
    monkeypatch.setattr(cli, "TIMEOUT", 3)
    monkeypatch.setattr(cli, "GRACE", 0.5)
    sent: list[int] = []
    real = os.killpg

    def killpg(group: int, sign: int) -> None:
        sent.append(sign)
        real(group, sign)

    monkeypatch.setattr(cli.os, "killpg", killpg)
    with pytest.raises(Unavailable, match="took too long"):
        fake.ask()
    pids = json.loads((fake.bin / "pids").read_text())
    assert (fake.bin / "asked").read_text() == "SIGTERM" and sent[0] == signal.SIGTERM
    assert all(_until(lambda pid=pid: _gone(pid)) for pid in pids)
    assert not procfs.OWN_FORKS


def test_shutdown_stops_a_question(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    fake.set(case="stubborn")
    monkeypatch.setattr(cli, "GRACE", 0.5)
    runner, failed = cli.CliSideChatRunner("box"), []

    def ask() -> None:
        try:
            fake.ask(runner)
        except Unavailable as error:
            failed.append(error)

    asking = threading.Thread(target=ask)
    asking.start()
    assert _until(lambda: (fake.bin / "pids").exists() and (fake.bin / "pids").read_text().endswith("]"))
    pids = json.loads((fake.bin / "pids").read_text())
    assert pids[0] in procfs.OWN_FORKS
    runner.close()
    asking.join(10)
    assert failed and (fake.bin / "asked").exists()
    assert all(_until(lambda pid=pid: _gone(pid)) for pid in pids) and not procfs.OWN_FORKS
    (fake.bin / "observed").unlink()
    with pytest.raises(Unavailable):  # none starts once it closed
        fake.ask(runner)
    assert not fake.asked
