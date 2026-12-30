"""`Session.left_mode`: a session whose agent's hooks last said that it is no longer in the permission mode it was
started in. Each agent's own words, what they do not tell, and what must not change it. Made-up data only."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.hooks.harnesses import HARNESSES
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux
from tests.test_codex_hooks import THREAD, bound_rollout

MODES = {"claude-code": "bypassPermissions", "codex": "full-access"}


class Rig:
    def __init__(self, app: FastAPI, tmux: FakeTmux, tmp_path: Path, runtime: str, mode: str | None) -> None:
        self.app, self.runtime = app, runtime
        made = app.state.sessions.create(CreateSession(runtime=runtime, cwd=str(tmp_path), permission_mode=mode))
        self.id = str(made.id)
        pane = next(p for p in tmux.panes.values() if p.info.session_name == made.tmux_session)
        self.token = pane.env.get("MUXTOWER_HOOK_TOKEN", "")
        self.of: dict[str, Any] = {}
        if runtime == "codex":
            self.of = {"transcript_path": str(bound_rollout(app, self.id, tmp_path)), "session_id": THREAD}

    def says(self, word: str | None, event: str = "PreToolUse", **more: Any) -> None:
        body = {"hook_event_name": event, "tool_name": "Bash", "tool_input": {}, **self.of, **more}
        if word is not None:
            body["permission_mode"] = word
        report = HARNESSES[self.runtime].event(json.dumps(body).encode())
        self.app.state.sessions.apply_hook(self.id, self.token, report)

    @property
    def left(self) -> bool:
        return bool(self.app.state.directory.get(self.id).left_mode)


@pytest.mark.parametrize("runtime", sorted(MODES))
def test_it_follows_what_the_agent_last_said(app: FastAPI, tmux: FakeTmux, tmp_path: Path, runtime: str) -> None:
    rig = Rig(app, tmux, tmp_path, runtime, MODES[runtime])
    assert rig.left is False  # nothing said yet: the mode it was started in counts
    rig.says("bypassPermissions")  # Codex's word too, though its mode is called otherwise
    assert rig.left is False
    rig.says("default")
    assert rig.left is True
    rig.says(None)  # no word of it: what was said last stays
    assert rig.left is True
    rig.says("bypassPermissions")
    assert rig.left is False


@pytest.mark.parametrize("runtime", sorted(MODES))
def test_a_subagents_mode_is_its_own(app: FastAPI, tmux: FakeTmux, tmp_path: Path, runtime: str) -> None:
    rig = Rig(app, tmux, tmp_path, runtime, MODES[runtime])
    rig.says("default", agent_id="helper-1")
    assert rig.left is False
    rig.says("default")
    rig.says("bypassPermissions", agent_id="helper-1")
    assert rig.left is True


def test_one_started_in_no_mode_of_its_own_left_none(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> None:
    rig = Rig(app, tmux, tmp_path, "claude-code", None)
    rig.says("plan")
    assert rig.left is False


CLAUDE_CODES = ("plan", "default", "acceptEdits", "auto", "bypassPermissions")


@pytest.mark.parametrize("mode", CLAUDE_CODES)
def test_claude_code_tells_of_each_of_its_modes(app: FastAPI, tmux: FakeTmux, tmp_path: Path, mode: str) -> None:
    rig = Rig(app, tmux, tmp_path, "claude-code", mode)
    for word in (*CLAUDE_CODES, "one of a later version"):
        rig.says(word)
        assert rig.left is (word != mode), word


@pytest.mark.parametrize("mode", ["untrusted", "on-request", "full-auto", "approve-for-me"])
def test_codex_tells_of_full_access_only(app: FastAPI, tmux: FakeTmux, tmp_path: Path, mode: str) -> None:
    rig = Rig(app, tmux, tmp_path, "codex", mode)
    for word in ("default", "bypassPermissions"):
        rig.says(word)
        assert rig.left is False


def test_a_mode_of_an_owners_file_is_not_known(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    folder = tmp_path / "config" / "runtimes"
    folder.mkdir(parents=True)
    (folder / "claude-code.toml").write_text(
        'name = "claude-code"\n[[permission_modes]]\nid = "mine"\nlabel = "Mine"\nargs = ["--mine"]\n'
    )
    rig = Rig(make_app(), tmux, tmp_path, "claude-code", "mine")
    rig.says("default")
    assert rig.left is False


def test_after_a_restart_it_is_not_known_until_the_next_word(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    rig = Rig(make_app(), tmux, tmp_path, "claude-code", "bypassPermissions")
    rig.says("default")
    assert rig.left is True
    rig.app = make_app()  # same state dir and tmux, fresh process state
    assert rig.left is False
    rig.says("acceptEdits")
    assert rig.left is True


def test_the_session_list_says_it(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    rig = Rig(app, tmux, tmp_path, "claude-code", "bypassPermissions")
    rig.says("plan")
    assert client.get(f"/v1/sessions/{rig.id}", headers=auth).json()["left_mode"] is True
