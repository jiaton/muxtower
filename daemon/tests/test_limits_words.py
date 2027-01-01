"""What agents, and the owner's terminal, hear of a usage limit its agent waits out. Made-up data only."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.cli.main import cmd_status
from muxtower.mcp.describe import owner_mark
from muxtower.mcp.service import ListArgs
from muxtower.sessions.failures import failure_said
from muxtower.sessions.models import Continues, Session
from tests.fakes import FakeTmux
from tests.test_limits_gate import later, words
from tests.test_limits_over import limited
from tests.test_releases import Team, lead_tasks, prompted
from tests.test_task_box import typed


@pytest.fixture
def team(app: FastAPI, client: TestClient, tmux: FakeTmux, tmp_path: Path) -> Team:
    return Team(app, client, tmux, tmp_path)


@pytest.fixture
def soon() -> datetime:
    return datetime.now(UTC) + timedelta(hours=1)


def at(state: Any, when: datetime | None = None, unseen: bool = False, sid: str = "a") -> Session:
    when = when or datetime.now().astimezone().replace(hour=15, minute=45)
    goes_on = Continues(state=state, by="agent", at=when, unseen=unseen) if state else None
    return limited(sid).model_copy(update={"continues": goes_on})


def test_the_words() -> None:
    zone = datetime.now().astimezone().strftime("%Z")
    assert failure_said(at("waits")) == f"usage limit, continues by itself at 15:45 {zone}"
    other_day = datetime(2031, 3, 4, 15, 45).astimezone()
    assert "at Mar 04 15:45" in failure_said(at("waits", other_day))
    assert failure_said(at("over")) == "usage limit is over, it has not continued"
    assert failure_said(at("over", unseen=True)) == "usage limit is over, its computer is offline"
    assert "its usage limit is reached" in failure_said(at(None))


@pytest.mark.parametrize(
    ("state", "why"),
    [("blocked", "something is in the way of resuming it"), ("not_known", "it may have continued or not")],
)
def test_one_that_was_to_be_resumed_and_needs_the_owner(state: str, why: str) -> None:
    said = f"usage limit is over, it needs the owner: {why}"
    assert failure_said(at(state)) == said
    assert owner_mark(at(state)) == f" · NEEDS THE OWNER · TURN FAILED: {said}"


@pytest.mark.parametrize("state", ["offered", "waits", "typing"])
def test_one_that_can_be_or_is_being_resumed_is_not_said_to_need_them(state: str) -> None:
    assert "NEEDS THE OWNER" not in owner_mark(at(state))


def test_who_needs_the_owner() -> None:
    assert owner_mark(at("waits")).startswith(" · TURN FAILED: usage limit, continues")
    assert owner_mark(at("over")).startswith(" · NEEDS THE OWNER · TURN FAILED: usage limit is over")


def test_lists_put_it_behind_those_that_need_the_owner(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    now = datetime.now(UTC)
    waits = at("waits").model_copy(update={"updated_at": now})
    offline = {"updated_at": now - timedelta(hours=1), "needs_attention": False, "offline": True}
    over = at("over", unseen=True, sid="b").model_copy(update=offline)
    monkeypatch.setattr(app.state.directory, "list", lambda: [waits, over])
    first, second = app.state.mcp.list_sessions(ListArgs()).splitlines()
    assert "name-b" in first and "name-a" in second

    answers = {"/v1/health": {"version": "1"}, "/v1/hub": {}, "/v1/nodes": []}
    daemon = SimpleNamespace(
        running=lambda: True, url="http://x", settings=SimpleNamespace(public_url=None),
        request=lambda _how, path, *_: answers.get(path, []),
    )  # fmt: skip
    monkeypatch.setattr("muxtower.cli.main.sessions_of", lambda _daemon: [waits, over])
    monkeypatch.setattr("muxtower.cli.main.offer", lambda *_: None)
    cmd_status(SimpleNamespace(), daemon)  # type: ignore[arg-type]
    shown = capsys.readouterr().out
    assert " ! name-b" in shown and "   name-a" in shown


def test_a_held_task_says_when_it_goes(team: Team, auth: dict[str, str], soon: datetime, app: FastAPI) -> None:
    words(team, "waits", soon)
    team.sends("one")
    team.tasks.deliver()
    [held] = team.client.get(f"/v1/sessions/{team.worker.id}/tasks", headers=auth).json()
    clock = soon.astimezone().strftime("%H:%M")
    assert "usage limit, continues by itself at" in held["held_note"] and clock in held["held_note"]
    assert "gets the task after that" in held["held_note"]


def test_a_sender_is_not_told_to_send_it_again(
    team: Team, auth: dict[str, str], soon: datetime, tmux: FakeTmux
) -> None:
    team.sends("Add retries")
    assert team.typed() == ["Add retries"]
    prompted(team, typed(team.pane)[0])
    words(team, "looking", ago=0)
    team.tasks.deliver()
    assert lead_tasks(team, auth) == []  # its screen is being read: known in a moment
    words(team, "waits", soon, ago=0)
    for _ in range(3):
        team.tasks.deliver()
    assert len(lead_tasks(team, auth)) == 1  # kept cut short: what was typed is whole
    [told] = [text for pane in tmux.panes.values() if pane is not team.pane for text in typed(pane)]
    assert "but its turn stopped: usage limit, continues by itself at" in told
    assert told.endswith(
        " It should go on with it by itself then: do not send it again now. You are not told if it does not: look at "
        "it ten minutes after that time, and send it again only if it has not gone on."
    )


def test_a_sender_hears_of_any_other_limit_as_before(team: Team, auth: dict[str, str], app: FastAPI) -> None:
    team.sends("Add retries")
    team.typed()
    prompted(team, typed(team.pane)[0])
    words(team, "looking", ago=0)
    team.tasks.deliver()
    later(app, seconds=16)
    team.tasks.deliver()
    [told] = lead_tasks(team, auth)
    assert "its turn failed: its usage limit is reached" in told and "send it again once that has passed" in told


def resumed_now(app: FastAPI, at: datetime) -> None:
    """muxtower is typing the line that resumes it: a few seconds."""
    app.state.directory.goes_on = lambda _session: Continues(state="typing", by="muxtower", at=at)


def test_one_being_resumed_reads_as_one_that_goes_on(
    team: Team, auth: dict[str, str], soon: datetime, app: FastAPI
) -> None:
    words(team, "waits", soon)
    resumed_now(app, soon)
    team.sends("one")
    team.tasks.deliver()
    [held] = team.client.get(f"/v1/sessions/{team.worker.id}/tasks", headers=auth).json()
    assert "continues by itself at" in held["held_note"] and "gets the task after that" in held["held_note"]


def test_a_sender_is_not_told_to_send_it_again_while_it_is_resumed(
    team: Team, auth: dict[str, str], soon: datetime, app: FastAPI
) -> None:
    team.sends("Add retries")
    team.typed()
    prompted(team, typed(team.pane)[0])
    words(team, "waits", soon, ago=0)
    resumed_now(app, soon)
    team.tasks.deliver()
    [told] = lead_tasks(team, auth)
    assert "but its turn stopped: usage limit, continues by itself at" in told
