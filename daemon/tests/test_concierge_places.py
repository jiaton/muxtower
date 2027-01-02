"""The concierge proposes a timer with a new session each time: where the owner named, never in its own folder
(`triggers/concierge_places.py`). Made-up data only."""

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.concierge.prompt import INSTRUCTIONS
from muxtower.errors import Invalid
from muxtower.sessions.models import SessionRole
from muxtower.triggers.concierge_places import checked, of_project
from muxtower.triggers.models import StartAction
from muxtower.triggers.tools import CreateArgs
from tests.fakes import FakeTmux
from tests.test_concierge_timers import Assistant

pytestmark = pytest.mark.usefixtures("signed_in")
PROJECT = "acme/web"
NO_PLACE = "needs a place the owner named"


class Proposes(Assistant):
    def __init__(self, app: FastAPI, tmux: FakeTmux, folder: Path) -> None:
        super().__init__(app, tmux, folder)
        self.cards: list[Any] = []
        app.state.push.notify_trigger_approval = lambda *a, **k: self.cards.append(a)
        app.state.teams.set_project(self.other, PROJECT)
        self.web = folder / "web"
        self.web.mkdir()

    def proposes(self, **place: Any) -> str:
        given = {"name": "nightly", "instruction": "Look", "every": 60, "new_session": True, **place}
        answer = self.rpc("tools/call", name="create_trigger", arguments=given)
        return str(answer["error"]["message"] if "error" in answer else answer["result"]["content"][0]["text"])

    def made(self, **place: Any) -> StartAction:
        said = self.proposes(**place)
        assert "waits for the owner's approval" in said, said
        made = self.store.by_name("nightly")
        assert made.approval.state == "pending" and isinstance(made.action, StartAction)
        assert f"a new session each time in {made.action.cwd}" in said
        return made.action

    def refused(self, match: str, **place: Any) -> None:
        said = self.proposes(**place)
        assert match in said, said
        assert self.store.all() == [] and self.cards == []


@pytest.fixture
def hub(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> Proposes:
    app = make_app(**{"concierge.enabled": True, "concierge.cwd": tmp_path / "own"})
    (tmp_path / "own").mkdir(exist_ok=True)
    return Proposes(app, tmux, tmp_path)


def test_a_folder_or_a_project_named_is_proposed_and_waits_for_the_owner(hub: Proposes) -> None:
    action = hub.made(cwd=str(hub.web))
    assert (action.cwd, action.machine, action.project) == (str(hub.web), None, None)
    panes = len(hub.tmux.panes)
    hub.at(60)
    assert len(hub.cards) == 1 and len(hub.tmux.panes) == panes  # nothing before the yes
    action = hub.made(cwd=str(hub.web), project=PROJECT)
    assert (action.cwd, action.project) == (str(hub.web), PROJECT)
    action = hub.made(project=PROJECT.upper())
    assert (action.cwd, action.machine, action.project) == (str(hub.folder), None, PROJECT)


def test_without_a_place_it_says_what_is_missing(hub: Proposes) -> None:
    hub.refused(NO_PLACE)
    hub.refused(NO_PLACE, project="  ", cwd="")
    hub.refused("`cwd` is for `new_session`", cwd=str(hub.web), new_session=False)
    hub.refused("no device named elsewhere", cwd="/srv/web", machine="elsewhere")
    hub.refused("no session of a project 'acme/none' runs", project="acme/none")
    hub.refused("there is no folder /srv/made-up on this machine", cwd="/srv/made-up")


@pytest.mark.parametrize(
    "cwd", ["~", " ~ ", "~/", "~/.", "~/x/..", "~/../x", "web", "./web", "../web", "~other/web", "./~/web"]
)
@pytest.mark.parametrize("node", [None, "laptop"])
def test_a_folder_is_named_whole_on_every_machine(cwd: str, node: str | None) -> None:
    with pytest.raises(Invalid, match="give its whole path, from / or ~/"):
        checked(cwd, node, "/srv/own")


def test_its_own_folder_by_no_spelling(hub: Proposes, monkeypatch: pytest.MonkeyPatch) -> None:
    own = hub.folder / "own"
    (own / "inside" / "deep").mkdir(parents=True)
    (hub.folder / "link").symlink_to(own / "inside")
    (hub.folder / "owner").mkdir()
    monkeypatch.setenv("HOME", str(hub.folder))
    for cwd in (own, own / "inside/deep", f"{hub.web}/../own", f"{own}/", hub.folder / "link", hub.folder / "link/deep",
                "~/own", "~/web/../own/inside"):  # fmt: skip
        hub.refused(f"is in your own folder ({own}): that one is private to you", cwd=str(cwd))
    assert hub.made(cwd="~/owner").cwd == "~/owner"  # only its name begins alike


def test_a_link_and_a_way_up_are_read_as_the_start_reads_them(hub: Proposes, monkeypatch: pytest.MonkeyPatch) -> None:
    """The start takes `..` away in the text first: `~/link/../own` is `~/own`, wherever the link leads."""
    monkeypatch.setenv("HOME", str(hub.folder))
    for made in ("own", "data/own", "data/x"):
        (hub.folder / made).mkdir(parents=True, exist_ok=True)
    (hub.folder / "link").symlink_to(hub.folder / "data" / "x")
    hub.refused("private to you", cwd="~/link/../own")


def test_a_disk_that_does_not_tell_capitals_apart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """As a Mac's: another spelling is the same folder."""
    own, other = tmp_path / "own", tmp_path / "OWN"
    own.mkdir()
    (other / "in").mkdir(parents=True)
    same = Path.samefile  # not what it asks: from Python 3.14 on that is no longer `os.path.samestat`
    both = {own.stat().st_ino, other.stat().st_ino}
    monkeypatch.setattr(Path, "samefile", lambda a, b: same(a, b) or {a.stat().st_ino, b.stat().st_ino} == both)
    with pytest.raises(Invalid, match="private to you"):
        checked(str(other / "in"), None, str(own))


@pytest.mark.parametrize("above", [".", ".."])
def test_where_its_folder_is_the_home_or_holds_it_only_that_very_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, above: str
) -> None:
    home = tmp_path / "users" / "me"
    (home / "web").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    own = (home / above).resolve()
    assert checked("~/web", None, str(own)) == "~/web"
    with pytest.raises(Invalid, match="private to you"):
        checked(f"{home}/web/../{above}", None, str(own))


def test_on_another_machine_the_card_alone_protects(hub: Proposes) -> None:
    hub.app.state.mcp.session_tools.machines = lambda: ["laptop"]
    own = str(hub.folder / "own")
    action = hub.made(cwd=own, machine="Laptop")
    assert (action.cwd, action.machine) == (own, "laptop")


def member(cwd: str, node: str | None = None, **more: Any) -> Any:
    session = {"cwd": cwd, "node": node, "on_host": True, "archived_at": None, "role": None, "machine": node or "nas"}
    source = more.pop("source", "git remote")
    return SimpleNamespace(project=PROJECT, project_source=source, session=SimpleNamespace(**session | more))


def test_a_projects_place_is_the_one_its_sessions_started_in() -> None:
    web = member("/srv/web")
    leaves = [
        member("/old", archived_at=1), member("/own", role=SessionRole.CONCIERGE), member("/cloud", on_host=False),
        member("/other", source="folder"), member(""),
    ]  # fmt: skip
    assert of_project(PROJECT, [web, member("/srv/web/"), *leaves], None, False) == (PROJECT, None, "/srv/web")
    there = member("/Users/me/web", "laptop")
    assert of_project(PROJECT, [there], None, False) == (PROJECT, "laptop", "/Users/me/web")
    assert of_project(PROJECT, [web, there], "laptop", True)[1:] == ("laptop", "/Users/me/web")
    for more in (there, member("/srv/web-2"), member("/srv/web", "laptop")):
        with pytest.raises(Invalid, match="in more than one folder .*/srv/web on nas.*give `cwd` and `machine`"):
            of_project(PROJECT, [web, more], None, False)
    with pytest.raises(Invalid, match="runs on that machine"):
        of_project(PROJECT, [web], "laptop", True)


def test_a_projects_folder_goes_through_the_same_check(hub: Proposes) -> None:
    own = hub.folder / "own"
    record = hub.app.state.sessions.repo.get(hub.other)
    record.cwd = str(own)
    hub.app.state.sessions.repo.upsert(record)
    hub.refused("private to you", project=PROJECT)


def test_what_it_reads_promises_just_that(hub: Proposes) -> None:
    tools = {t["name"]: t for t in hub.rpc("tools/list")["result"]["tools"]}
    shown = tools["create_trigger"]
    assert {"new_session", "project", "cwd", "machine"} <= shown["inputSchema"]["properties"].keys()
    assert "with `when_session`" in shown["inputSchema"]["properties"]["to"]["description"]
    assert "like yours" not in json.dumps(shown)
    assert "wait for the owner's approval" in shown["description"]
    assert "new_session" not in json.dumps(tools["set_timer_for"])
    assert "when_session" not in json.dumps(tools["set_timer_for"])
    [rule] = [" ".join(r.split()) for r in INSTRUCTIONS.split("\n- ") if r.startswith("Make a timer")]
    assert "the project or folder the owner named (none named: ask)" in rule and "only once they approve it" in rule
    assert "What a tool refuses you, tell the owner" in rule


def test_an_ordinary_session_has_none_of_these_fields(hub: Proposes) -> None:
    assert not {"project", "cwd", "machine"} & CreateArgs.model_json_schema()["properties"].keys()
    said = hub.asks("create_trigger", hub.other, name="own", instruction="Look", every=60, new_session=True,
                    cwd=str(hub.web))  # fmt: skip
    assert f"in {hub.folder}" in said and str(hub.web) not in said
