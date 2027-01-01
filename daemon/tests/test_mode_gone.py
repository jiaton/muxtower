"""A permission mode its CLI no longer has: every start in it is refused, saying so, never made in another mode
(Codex 0.149 dropped "untrusted", and nothing else in it asks as much)."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.errors import Conflict, Forbidden
from muxtower.runtimes.spec import load_runtimes
from muxtower.runtimes.version import at_least, version_of
from muxtower.sessions.interrupted import resume_args
from muxtower.sessions.launch import agent_may_ask
from muxtower.sessions.models import CreateSession
from tests.fakes import FakeTmux
from tests.test_triggers_pipeline import Rig

CODEX = load_runtimes(None)["codex"].config
SAID = "Codex 0.172.0 removed the permission mode 'untrusted'"


def says(app: FastAPI, said: str) -> list[Sequence[str]]:
    asked: list[Sequence[str]] = []

    def run(argv: Sequence[str]) -> str:
        asked.append(argv)
        return said

    app.state.sessions.ask_version = run
    return asked


def start(client: TestClient, auth: dict[str, str], tmp_path: Path, **more: Any) -> Any:
    return client.post("/v1/sessions", json={"runtime": "codex", "cwd": str(tmp_path), **more}, headers=auth)


def test_a_start_in_it_is_refused_with_the_reason(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    asked = says(app, "codex-cli 0.172.0\n")
    refused = start(client, auth, tmp_path, permission_mode="untrusted")
    assert refused.status_code == 409 and SAID in refused.json()["detail"]
    assert refused.json()["code"] == "mode_gone"
    assert "Pick another mode (Ask for approval, " in refused.json()["detail"]
    assert "Full access" not in refused.json()["detail"]
    assert asked == [["/usr/bin/codex", "--version"]]  # the one tmux would run
    assert tmux.panes == {} and app.state.sessions.list() == []


def test_a_default_holding_it_never_falls_back_to_the_agents_own_settings(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    app = make_app(launch={"mode": {"codex": "untrusted"}})
    says(app, "codex-cli 0.172.0")
    with pytest.raises(Conflict, match=SAID):
        app.state.sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path)))
    assert tmux.panes == {}
    app.state.sessions.create(CreateSession(runtime="codex", cwd=str(tmp_path), permission_mode="on-request"))
    assert len(tmux.panes) == 1


@pytest.mark.parametrize("said", ["codex-cli 0.148.0", ""], ids=["it still has it", "no version said"])
def test_else_its_cli_is_started_in_it_as_asked(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path, said: str
) -> None:
    says(app, said)
    started = start(client, auth, tmp_path, permission_mode="untrusted")
    assert started.is_success and started.json()["permission_mode"] == "untrusted"


def test_its_version_is_asked_only_for_such_a_mode(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmp_path: Path
) -> None:
    asked = says(app, "codex-cli 0.172.0")
    for mode in ("agent", "on-request", "full-auto", "approve-for-me", "full-access"):
        assert start(client, auth, tmp_path, permission_mode=mode).json()["permission_mode"] == (
            None if mode == "agent" else mode
        )
    assert asked == []


def test_a_session_started_in_it_before_is_not_started_again_in_another(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, tmp_path: Path
) -> None:
    sid = start(client, auth, tmp_path, permission_mode="untrusted").json()["id"]
    sessions = app.state.sessions
    record, runtime = sessions.record(sid), sessions.resolve_runtime("codex")
    says(app, "codex-cli 0.172.0")
    panes = len(tmux.panes)
    with pytest.raises(Conflict, match=SAID) as refused:
        sessions.launch(runtime, str(tmp_path), resume_args(record, runtime.config), None, hooks=True, again=record)
    said = str(refused.value)  # what is so: there is no mode to pick for it
    assert "cannot be started again on this Codex" in said and "Pick" not in said
    assert len(tmux.panes) == panes and sessions.record(sid).launch_args == ["--ask-for-approval", "untrusted"]


def test_a_session_to_continue_here_hears_it_before_it_is_archived(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = make_app(launch={"mode": {"codex": "untrusted"}})
    sessions = app.state.sessions
    monkeypatch.setattr(sessions, "_launchable", lambda *_: (None, None))  # its transcript and login are there
    asked = says(app, "codex-cli 0.172.0")
    assert SAID in (sessions.preflight_resume("codex", str(tmp_path), "conversation") or "")
    assert len(asked) == 1 and tmux.panes == {}
    says(app, "codex-cli 0.148.0")
    assert sessions.preflight_resume("codex", str(tmp_path), "conversation") is None


def test_a_triggers_start_says_so(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> None:
    rig = Rig(make_app(launch={"mode": {"codex": "untrusted"}}, triggers={"start_mode": {"codex": "untrusted"}}), tmux)
    says(rig.app, "codex-cli 0.172.0")
    action = {"kind": "start", "cwd": str(tmp_path), "runtime": "codex", "message": "Triage it."}
    tid, _ = rig.make(name="inbox", action=action)
    assert SAID in rig.fire(tid, {"n": 1})["detail"]
    assert tmux.panes == {}


def test_an_agent_held_to_full_auto_may_not_pick_a_mode_that_leaves_the_sandbox_unasked() -> None:
    agent_may_ask(CODEX, "on-request", "agent", False)
    for default in ("agent", "on-request", "full-auto"):
        with pytest.raises(Forbidden):
            agent_may_ask(CODEX, "approve-for-me", default, False)
    agent_may_ask(CODEX, "full-auto", "approve-for-me", False)
    with pytest.raises(Forbidden):
        agent_may_ask(CODEX, "on-request", "untrusted", False)  # it lets more run unasked


def test_versions_are_compared_by_number() -> None:
    assert at_least("0.149.0", "0.149") and at_least("0.149", "0.149.0") and at_least("1.0", "0.149.0")
    assert not at_least("0.99.9", "0.149.0")
    assert version_of("codex", ["--version"], lambda _: "codex-cli 0.172.0") == "0.172.0"
    assert version_of("codex", [], lambda _: "codex-cli 0.172.0") is None
