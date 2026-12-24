"""A side question about a Claude Code session: whose conversation it is, and that its fork is never one of ours."""

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI

from muxtower.agents.account_models import AccountBinding
from muxtower.errors import Conflict
from muxtower.infra import procfs
from muxtower.nodes.source import NodeSource
from muxtower.sessions.claude_processes import ClaudeProcesses
from muxtower.sessions.models import CreateSession, Session
from muxtower.side_chat.adapters import ADAPTERS
from muxtower.side_chat.models import AskSideChat
from tests.fakes import FakeTmux

ADDRESSES = ADAPTERS["claude-print"].address_env
BODY = AskSideChat(question="What is left?")


class Active:
    def __init__(self, app: FastAPI, home: Path, cwd: Path) -> None:
        self.app, self.home = app, home
        self.local = app.state.sessions
        self.sid = self.local.create(CreateSession(runtime="claude-code", cwd=str(cwd), name="Plan the launch")).id
        self.agent = str(uuid4())
        self.local.repo.upsert(replace(self.local.record(self.sid), launch_home=str(home), agent_id=self.agent))
        self.path = home / "projects" / "-made-up" / f"{self.agent}.jsonl"
        self.path.parent.mkdir(parents=True)
        self.path.write_text("{}\n")
        self.local.live_of(self.sid).transcript = str(self.path)
        self.runner = Mock(return_value="Answer")
        app.state.side_chat.runner.ask = self.runner

    def ask(self, body: AskSideChat = BODY) -> str:
        key = self.local.get(self.sid).capabilities.side_chat
        assert key
        answer: str = self.app.state.side_chat.ask(self.sid, key, body).assistant_message.content
        return answer

    def process(self, pid: int, **info: Any) -> Path:
        folder = self.home / "sessions"
        folder.mkdir(exist_ok=True)
        path = folder / f"{pid}.json"
        path.write_text(json.dumps({"pid": pid, "cwd": "/made/up", "kind": "interactive"} | info))
        return path


@pytest.fixture
def active(make_app: Callable[..., FastAPI], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Active:
    home = tmp_path / "login"
    home.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home))
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", *ADDRESSES):
        monkeypatch.delenv(name, raising=False)
    (home / ".credentials.json").write_text('{"claudeAiOauth":{"accessToken":"made-up","refreshToken":"made-up"}}')
    return Active(make_app(), home, tmp_path)  # made once its login folder is set: its readers look there


def dead_pid() -> int:
    pid = os.fork()
    if not pid:
        os._exit(0)
    os.waitpid(pid, 0)
    return pid


def test_offered_and_asked_with_its_transcript(active: Active) -> None:
    caps = active.local.get(active.sid).capabilities
    assert caps.side_chat and caps.side_chat_cost_note
    assert active.ask() == "Answer"
    call = active.runner.call_args
    assert call.args[2] == str(active.path) and call.kwargs["home_value"] == str(active.home)
    assert "may still be working" in call.args[3] and "may still be running" in call.args[3]


def test_a_default_login_is_left_unnamed(active: Active, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    accounts = active.local.accounts
    monkeypatch.setattr(accounts, "home", tmp_path / "user")
    home = tmp_path / "user" / ".claude"
    active.home.rename(tmp_path / "moved")
    home.parent.mkdir()
    (tmp_path / "moved").rename(home)
    active.local.repo.upsert(replace(active.local.record(active.sid), launch_home=str(home)))
    active.local.live_of(active.sid).transcript = str(home / active.path.relative_to(active.home))
    assert active.ask() == "Answer"
    assert active.runner.call_args.kwargs["home_value"] is None


def test_an_account_names_its_folder(active: Active, monkeypatch: pytest.MonkeyPatch) -> None:
    binding = AccountBinding(id="work", runtime="claude-code", root=active.home, label="Work")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    monkeypatch.setattr(active.local.accounts, "resolve", lambda *_: binding)
    monkeypatch.setattr(active.local.accounts, "display", lambda *_: "Work")
    active.local.repo.upsert(replace(active.local.record(active.sid), account=binding))
    assert active.ask() == "Answer"
    assert active.runner.call_args.kwargs["home_value"] == str(active.home)


@pytest.mark.parametrize("excerpt", [False, True])
def test_a_custom_address_is_refused(active: Active, monkeypatch: pytest.MonkeyPatch, excerpt: bool) -> None:
    """The session's requests go through a gateway: a fork, not told of it, would go past it."""
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://gateway.example.com")
    with pytest.raises(Conflict, match=r"^Side chat doesn't run through a custom API address yet\.$"):
        active.ask(AskSideChat(question="Now?", excerpt=excerpt))
    assert not active.runner.called
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "")
    assert active.ask() == "Answer"


@pytest.mark.parametrize("excerpt", [False, True])
def test_a_custom_address_of_the_tmux_server_is_refused(active: Active, tmux: FakeTmux, excerpt: bool) -> None:
    """The daemon has none, the server its sessions start in does."""
    tmux.launch_environment = {"ANTHROPIC_BASE_URL": "https://gateway.example.com"}
    with pytest.raises(Conflict, match=r"^Side chat doesn't run through a custom API address yet\.$"):
        active.ask(AskSideChat(question="Now?", excerpt=excerpt))
    assert not active.runner.called
    tmux.launch_environment = {"MADE_UP": "x"}
    assert active.ask() == "Answer"


SETTINGS = ("login/settings.json", ".claude/settings.json", ".claude/settings.local.json")
NAMING = [{"env": {name: "made-up-value"}} for name in (
    "ANTHROPIC_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_USE_ANTHROPIC_AWS", "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD", "CLAUDE_CODE_USE_MANTLE",
    "CLAUDE_CODE_USE_GATEWAY", "CLAUDE_CODE_USE_GATEWAY_AUTH", "ANTHROPIC_UNIX_SOCKET",
)] + [{"apiKeyHelper": "made-up-value"}]  # fmt: skip


def write_settings(root: Path, file: str, data: object) -> None:
    path = root / file
    path.parent.mkdir(exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))


@pytest.mark.parametrize("excerpt", [False, True])
@pytest.mark.parametrize("file", SETTINGS)
def test_a_provider_in_its_settings_is_refused(
    active: Active, tmp_path: Path, caplog: pytest.LogCaptureFixture, file: str, excerpt: bool
) -> None:
    for naming in NAMING:
        write_settings(tmp_path, file, {"model": "made-up"} | naming)
        with pytest.raises(Conflict, match="doesn't run through a custom API address, key or provider") as refused:
            active.ask(AskSideChat(question="Now?", excerpt=excerpt))
        assert "made-up-value" not in str(refused.value) + caplog.text
    assert not active.runner.called


@pytest.mark.parametrize("file", SETTINGS)
@pytest.mark.parametrize("data", ["{broken", "", "[]", {"env": "made-up"}, "[" * 100_000])
def test_settings_that_cannot_be_read_are_refused(active: Active, tmp_path: Path, file: str, data: object) -> None:
    write_settings(tmp_path, file, data)
    with pytest.raises(Conflict, match="can't read Claude Code's settings"):
        active.ask()
    assert not active.runner.called


def _worktree(main: Path, linked: Path) -> None:
    """A linked worktree as `git worktree add` leaves it."""
    git_dir = main / ".git" / "worktrees" / linked.name
    git_dir.mkdir(parents=True)
    linked.mkdir()
    (linked / ".git").write_text(f"gitdir: {git_dir}\n")
    (git_dir / "HEAD").write_text("ref: refs/heads/made-up\n")
    (git_dir / "commondir").write_text("../..\n")
    (git_dir / "gitdir").write_text(f"{linked / '.git'}\n")


@pytest.mark.parametrize("place", ["sub", "linked", "linked/sub", "alone"])
@pytest.mark.parametrize(("file", "counts"), [("settings.local.json", True), ("settings.json", False)])
def test_the_repositorys_local_settings_count(
    active: Active, tmp_path: Path, place: str, file: str, counts: bool
) -> None:
    """Claude Code takes the local file from the repository's root and its main worktree too, settings.json only
    from its own folder; outside the repository neither is its."""
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    (main / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    _worktree(main, tmp_path / "linked")
    cwd = main / "sub" if place == "sub" else tmp_path / place
    cwd.mkdir(parents=True, exist_ok=True)
    active.local.repo.upsert(replace(active.local.record(active.sid), cwd=str(cwd)))
    write_settings(main, f".claude/{file}", {"env": {"ANTHROPIC_BASE_URL": "https://gateway.example.com"}})
    if counts and place != "alone":
        with pytest.raises(Conflict, match="Claude Code's settings name one"):
            active.ask()
        assert not active.runner.called
    else:
        assert active.ask() == "Answer"


@pytest.mark.parametrize("name", ADDRESSES)
def test_each_address_counts_wherever_it_is_set(
    active: Active, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    tmux.launch_environment = {name: "made-up"}
    with pytest.raises(Conflict, match="custom API address yet"):
        active.ask()
    tmux.launch_environment = None
    monkeypatch.setenv(name, "made-up")
    with pytest.raises(Conflict, match="custom API address yet"):
        active.ask()
    assert not active.runner.called


def test_settings_that_are_no_plain_file_are_refused(active: Active) -> None:
    (active.home / "settings.json").mkdir()
    with pytest.raises(Conflict, match="can't read Claude Code's settings"):
        active.ask()


def test_other_settings_are_no_matter(active: Active, tmp_path: Path) -> None:
    assert active.ask() == "Answer"  # no file at all
    unset = {"ANTHROPIC_BASE_URL": "", "ANTHROPIC_API_KEY": None, "CLAUDE_CODE_USE_POWERSHELL_TOOL": "1"}
    for file in SETTINGS:
        write_settings(tmp_path, file, {"env": unset, "apiKeyHelper": "", "model": "made-up"})
    assert active.ask() == "Answer"


def test_remote_control_on(active: Active) -> None:
    active.local.live_of(active.sid).remote_id = "cse_mine"
    active.process(os.getpid(), sessionId=active.agent, bridgeSessionId="session_mine")
    assert active.ask() == "Answer"


@pytest.mark.parametrize("case", ["none", "other", "stale", "stale beside another", "two"])
def test_remote_control_not_this_conversation(active: Active, case: str) -> None:
    active.local.live_of(active.sid).remote_id = "cse_mine"
    bridge = {"bridgeSessionId": "session_mine"}
    if case == "other":
        active.process(os.getpid(), sessionId=str(uuid4()), **bridge)
    if case.startswith("stale"):
        active.process(dead_pid(), sessionId=active.agent, **bridge)
    if case == "stale beside another":
        active.process(os.getpid(), sessionId=str(uuid4()), **bridge)
    if case == "two":
        active.process(os.getpid(), sessionId=active.agent, **bridge)
        active.process(os.getppid(), sessionId=str(uuid4()), **bridge)
    with pytest.raises(Conflict, match="cannot be verified"):
        active.ask()
    assert not active.runner.called


def _tree(proc: Path, parents: dict[int, int]) -> None:
    for pid, parent in parents.items():
        (proc / str(pid)).mkdir(parents=True, exist_ok=True)
        (proc / str(pid) / "stat").write_text(f"{pid} (x) S {parent} " + "0 " * 17 + "77 0")


def test_a_fork_is_never_the_panes_agent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The daemon runs in a pane muxtower knows: its fork is that pane's descendant, with a process file as any
    Claude Code's. Only the exact process is left out, and only while it is the daemon's."""
    proc, home, own, other = tmp_path / "proc", tmp_path / "login", str(uuid4()), str(uuid4())
    pane, daemon, fork, agent = 900001, 900002, 900003, 900004
    (home / "sessions").mkdir(parents=True)

    def write(pid: int, session: str, name: str) -> None:
        folder = home / "projects" / "-made-up"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{session}.jsonl").write_text("{}\n")
        info = {"pid": pid, "sessionId": session, "cwd": "/made/up", "kind": "interactive",
                "entrypoint": "sdk-cli", "name": name, "procStart": "77"}  # fmt: skip
        (home / "sessions" / f"{pid}.json").write_text(json.dumps(info))

    _tree(proc, {pane: 1, daemon: pane, fork: daemon})
    write(fork, own, "a side question")
    reader = ClaudeProcesses(home, proc)
    assert reader.name(pane) == "a side question"  # what it would be taken for
    monkeypatch.setattr(procfs, "OWN_FORKS", {fork})
    reader = ClaudeProcesses(home, proc)
    assert reader.name(pane) is None and reader.transcript(pane) is None and reader.remote_id(pane) is None
    assert reader.running() == {} and reader.ended_bridges() == {} and reader.former_remote_ids(pane) == []
    _tree(proc, {agent: pane})  # an agent of the pane's own, headless too, is still found
    write(agent, other, "real work")
    assert ClaudeProcesses(home, proc).name(pane) == "real work"


@pytest.mark.parametrize("case", ["running", "left", "not ours"])
def test_a_fork_adds_and_changes_no_session(
    active: Active, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    """The daemon in a session's own pane, its fork a real child. "not ours" shows the session would take its name."""
    monitor, directory = active.app.state.monitor, active.app.state.directory
    pane = next(iter(tmux.panes.values()))
    monkeypatch.setattr(FakeTmux, "_info", _with_pid(FakeTmux._info, os.getpid()))
    monitor.tick()

    def listed() -> list[dict[str, Any]]:
        return [s.model_dump(exclude={"updated_at"}) for s in directory.list()]

    before = listed()
    fork = subprocess.Popen(["sleep", "60"], start_new_session=True)  # noqa: S603, S607
    try:
        monkeypatch.setattr(procfs, "OWN_FORKS", set() if case == "not ours" else {fork.pid})
        if case == "left":
            fork.kill()
            fork.wait()
        active.process(
            fork.pid, sessionId=str(uuid4()), entrypoint="sdk-cli", name="a side question", cwd="/made/up/tmp"
        )
        pane.screen += "\nmore"  # a pane that did not change is not read again
        monitor.tick()
        after = listed()
        assert len(after) == len(before) == len(tmux.panes)
        if case == "not ours":
            assert after[0]["agent_name"] == "a side question"
        else:
            assert after[0]["agent_name"] is None and after[0]["remote_id"] is None
            assert after[0]["name"] == before[0]["name"] and after[0]["state"] == before[0]["state"]
            assert active.local.record(active.sid).agent_id == active.agent
            assert active.local.live_of(active.sid).transcript in (None, str(active.path))
    finally:
        fork.kill()
        fork.wait()


def _with_pid(info: Any, pid: int) -> Any:
    return lambda self, found: replace(info(self, found), pid=pid)


def test_an_excerpt_names_the_model_when_known(active: Active) -> None:
    from muxtower.sessions.models import Conversation, ConversationItem, ConversationItemKind

    directory = active.app.state.side_chat.directory
    item = ConversationItem(seq=1, kind=ConversationItemKind.REPLY, text="public reply")
    directory.conversation = Mock(return_value=Conversation(session_id=active.sid, latest_seq=1, items=[item]))
    for named, passed in (("made-up-model", "made-up-model"), ("<synthetic>", None), ("--flag", None), (None, None)):
        directory.token_usage = Mock(return_value=Mock(model=named))
        active.ask(AskSideChat(question="Now?", excerpt=True))
        assert active.runner.call_args.args[2] is None
        assert active.runner.call_args.kwargs["model"] == passed


def test_on_a_node(active: Active) -> None:
    service = active.app.state.side_chat
    session = active.local.get(active.sid)
    service.directory.get = Mock(return_value=session.model_copy(update={"node": "worker"}))
    service.remote = service.local
    assert active.ask() == "Answer"


@pytest.mark.parametrize("protocol", [8, 9])
def test_an_older_node_offers_none(active: Active, protocol: int) -> None:
    """A node too old to be asked: not offered, and said to cost nothing, without an error."""
    nodes = Mock()
    node = Mock(online=True, sessions={}, link=Mock(protocol_version=protocol))
    node.record.name = "worker"
    caps = NodeSource(nodes).view(node, active.local.get(active.sid)).capabilities
    assert bool(caps.side_chat) == bool(caps.side_chat_cost_note) == (protocol == 9)


def test_a_node_from_before_the_note(active: Active) -> None:
    """A session as an earlier muxtower lists it, without the new field."""
    session = active.local.get(active.sid).model_dump(mode="json")
    del session["capabilities"]["side_chat_cost_note"]
    assert Session.model_validate(session).capabilities.side_chat_cost_note is None
