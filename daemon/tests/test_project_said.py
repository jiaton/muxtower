"""The tools say where a session's project comes from: its folder's name, git, or set. An agent that
copies a folder's name into another folder's start sets a project of that name: it is told which it was. What is
not known is not guessed. Made-up data only."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.mcp.describe import line
from muxtower.sessions.models import CreateSession, GitPlace
from muxtower.teams.checkout import project_of
from muxtower.teams.placing import place_new
from muxtower.teams.ports import TeamRecord
from tests.fakes import FakeTmux, mcp_bearer
from tests.test_notify_text import session
from tests.test_teams import _git, _tool

SAID = [
    ("folder", "project tools (from its folder) ·"),
    ("git remote", "project tools (from git) ·"),
    ("git root", "project tools (from git) ·"),
    ("set", "project tools (set) ·"),
    (None, "project tools ·"),  # an older daemon does not say: neither do we
]


def _committed(cwd: Path) -> None:
    _git(cwd, "init", "-q", "-b", "main")
    _git(cwd, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x")


class Lead:
    """A session in the folder `a/tools`, which calls the tools as itself."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, tmp_path: Path, remote: str | None = None) -> None:
        self.app, self.client, self.root, self.tmux = app, TestClient(app), tmp_path, tmux
        self.home = self.repository("a/tools", remote) if remote else self.folder("a/tools")
        self.id = app.state.sessions.create(CreateSession(runtime="claude", cwd=self.home, name="lead")).id
        self.token = mcp_bearer(next(iter(tmux.panes.values())))

    def folder(self, path: str) -> str:
        (self.root / path).mkdir(parents=True, exist_ok=True)
        return str(self.root / path)

    def repository(self, path: str, remote: str | None = None) -> str:
        cwd = Path(self.folder(path))
        _committed(cwd)
        if remote:
            _git(cwd, "remote", "add", "origin", remote)
        return str(cwd)

    def tool(self, name: str, /, **arguments: Any) -> str:
        return _tool(self.client, self.token, name, **arguments)

    def says(self, sid: str) -> str:
        """The first line of my_team, as that session gets it."""
        name = self.app.state.directory.get(sid).tmux_session
        token = mcp_bearer(next(p for p in self.tmux.panes.values() if p.info.session_name == name))
        return _tool(self.client, token, "my_team").splitlines()[0]

    def start(self, cwd: str, **arguments: Any) -> tuple[str, str]:
        """What the answer says of its project, and the session's line in list_sessions."""
        said = self.tool("start_session", cwd=cwd, **arguments)
        sid = said.split("(", 1)[1].split(")", 1)[0]
        self.app.state.teams.members()  # worked out, as `placing.py` does once it is listed
        listed = next(x for x in self.tool("list_sessions").splitlines() if x.startswith(sid))
        return said, listed


@pytest.fixture
def lead(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> Lead:
    return Lead(make_app(), tmux, tmp_path)


@pytest.mark.parametrize(("source", "said"), SAID)
def test_a_line_says_where_its_project_comes_from(source: str | None, said: str) -> None:
    there = session(project="tools", project_auto=source not in (None, "set"), project_source=source)
    assert f" · {said} @hub" in line(there, "hub")


def test_the_same_folder_and_another_one_are_said_to_be_folders(lead: Lead) -> None:
    for cwd, name in ((lead.home, "tools"), (lead.folder("a/notes"), "notes")):
        answer, listed = lead.start(cwd, name="mate")
        assert answer.endswith(f"project {name} (only its folder's name so far).")  # never waits for git
        assert f"project {name} (from its folder) ·" in listed


def test_a_folders_name_given_to_another_folder_is_said_to_be_set(lead: Lead) -> None:
    """The parent's project is only its folder's name, `tools`: given for another folder, it makes a project."""
    assert lead.app.state.teams.find(lead.id).project_source == "folder"
    answer, listed = lead.start(lead.folder("a/notes"), project="tools")
    assert answer.endswith("project tools (set).") and "project tools (set) ·" in listed


def test_a_folder_of_the_same_name_elsewhere_works_it_out_by_itself(lead: Lead) -> None:
    answer, listed = lead.start(lead.folder("b/tools"), project="tools")
    assert answer.endswith("project tools (from its folder).") and "project tools (from its folder) ·" in listed


@pytest.mark.parametrize(("remote", "project"), [("https://example.com/acme/shop.git", "acme/shop"), (None, "shop")])
def test_a_git_folder_is_said_to_be_from_git(lead: Lead, remote: str | None, project: str) -> None:
    answer, listed = lead.start(lead.repository("shop", remote))
    assert answer.endswith("project shop (only its folder's name so far).")
    assert f"project {project} (from git) ·" in listed


@pytest.mark.parametrize("answers", [False, True])
def test_a_git_leads_project_is_said_to_be_gits_only_where_git_says_so_too(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path, answers: bool
) -> None:
    """`join` keeps the lead's source for a mate whose folder git does not answer in: no proof that git said it."""
    remote = "https://example.com/acme/shop.git"
    lead = Lead(make_app(), tmux, tmp_path, remote)
    teams = lead.app.state.teams
    assert "project acme/shop (from its git remote)" in lead.says(lead.id)
    mates = lead.repository("clone", remote) if answers else lead.folder("notes")
    read = teams.checkouts.read
    teams.checkouts.read = lambda cwd: read(cwd) if answers else replace(project_of(None, None, cwd), known=False)
    answer, listed = lead.start(mates)
    sid = listed.split(" ", 1)[0]
    kept = teams.kept(sid)
    assert (kept.project, kept.project_auto, kept.project_source) == ("acme/shop", True, "git remote")
    assert answer.endswith("project acme/shop.")
    said = "project acme/shop (from git) · @" if answers else "project acme/shop · @"
    assert said in listed and said in lead.tool("read_session", session_id=sid).splitlines()[0]
    assert lead.says(sid).endswith("project acme/shop" + (" (from its git remote)" if answers else ""))


@pytest.mark.parametrize("git", [True, False])
def test_a_nodes_session_kept_as_gits_goes_by_the_git_its_node_reports(app: FastAPI, git: bool) -> None:
    node, _ = app.state.nodes.claim("build-box")
    place = GitPlace(repo="/srv/shop", worktree="/srv/shop", branch="main", remote="acme/shop") if git else None
    view = session(id="worker", name="worker", machine=node, on_host=True, cwd="/srv/shop", git=place)
    app.state.nodes.on_event(node, "sessions", [view.model_dump(mode="json")])
    teams = app.state.teams
    teams.place(f"{node}~worker", "acme/shop", "git remote")
    assert teams.told_source(app.state.directory.get(f"{node}~worker")) == ("git remote" if git else None)


def test_a_project_that_was_set_stays_and_a_mate_joins_it_as_set(lead: Lead) -> None:
    assert "project tools (from its folder)" in lead.tool("my_team").splitlines()[0]
    lead.tool("set_project", project="acme/launch")
    place_new(lead.app.state.teams)
    assert "project acme/launch (set)" in lead.tool("my_team").splitlines()[0]
    # No project given, in a git folder of its own: the caller's, as the help says.
    answer, listed = lead.start(lead.repository("shop"))
    assert answer.endswith("project acme/launch (set).")
    assert "project acme/launch (set) ·" in listed


def test_a_folder_git_has_not_answered_for_is_not_said_to_be_outside_git(lead: Lead) -> None:
    notes = lead.folder("a/notes")
    lead.app.state.teams.checkouts.read = lambda cwd: replace(project_of(None, None, cwd), known=False)
    answer, listed = lead.start(notes)
    assert answer.endswith("project notes (only its folder's name so far).")
    assert "no role · @" in listed  # none kept: none said


@pytest.mark.parametrize(
    ("told", "said"),
    [
        ({"project_auto": True, "project_source": "git remote"}, "acme/shop (from git)"),
        ({"project_auto": True, "project_source": "folder"}, "acme/shop (from its folder)"),
        ({"project_auto": False, "project_source": "set"}, "acme/shop (set)"),
        ({"project_auto": True}, "acme/shop"),  # older nodes: worked out or not, but never from what
        ({}, "acme/shop"),
    ],
)
def test_a_nodes_session_says_only_what_its_node_told(app: FastAPI, told: dict[str, Any], said: str) -> None:
    node, _ = app.state.nodes.claim("build-box")
    view = session(id="worker", name="worker", machine=node, on_host=True).model_dump(mode="json")
    for field in ("project_auto", "project_source"):
        view.pop(field)
    app.state.nodes.on_event(node, "sessions", [{**view, "project": "acme/shop", **told}])
    there = app.state.directory.get(f"{node}~worker")
    assert f"project {said} ·" in line(there, "hub")
    from muxtower.mcp.describe import project_said

    me = app.state.teams.find(there.id)
    assert project_said(me.project, app.state.teams.told_source(me.session, me.project_source)) == said


def test_a_project_kept_without_its_source_is_said_by_its_name_alone(lead: Lead) -> None:
    """A row from before sources were kept: the listing guesses one from the name, the tools do not repeat it."""
    teams = lead.app.state.teams
    for project, guessed in (("tools", "folder"), ("acme/shop", "git remote")):
        teams._save(TeamRecord(lead.id, project=project, project_auto=True))
        assert lead.app.state.directory.get(lead.id).project_source == guessed
        assert lead.tool("my_team").splitlines()[0].endswith(f"project {project}")
        assert f"project {project} · @" in lead.tool("list_sessions")
        assert f"project {project} · @" in lead.tool("read_session", session_id=lead.id).splitlines()[0]


def test_the_help_says_what_giving_a_project_does_and_when_to_leave_it_out(lead: Lead) -> None:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    tools = lead.client.post("/v1/mcp", json=body, headers={"Authorization": f"Bearer {lead.token}"}).json()
    start = next(t for t in tools["result"]["tools"] if t["name"] == "start_session")
    said = start["inputSchema"]["properties"]["project"]["description"]
    assert said.startswith("left out: yours, or, if yours is only its folder's name, the new folder's own.")
    assert "is set, unless the folder works it out itself" in said and "set elsewhere" in said


def test_a_name_set_elsewhere_is_joined_as_set_even_where_the_folder_works_it_out(lead: Lead) -> None:
    lead.tool("set_project", project="notes")
    answer, _ = lead.start(lead.folder("a/notes"), project="notes")
    assert answer.endswith("project notes (set).")


def test_my_team_says_which_of_gits_names_it_is(
    make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path
) -> None:
    shop = tmp_path / "shop"
    shop.mkdir()
    _committed(shop)
    app = make_app()
    app.state.sessions.create(CreateSession(runtime="claude", cwd=str(shop), name="lead"))
    token = mcp_bearer(next(iter(tmux.panes.values())))
    assert "project shop (from its git root)" in _tool(TestClient(app), token, "my_team").splitlines()[0]
