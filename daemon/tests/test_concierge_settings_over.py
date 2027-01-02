"""What the owner set on the concierge by hand goes on with the one that takes its place: once, and never in the way of
its triggers or of the archive. Made-up data only."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict
from muxtower.triggers.models import DeliverAction
from tests.fakes import FakeTmux, is_concierge
from tests.test_concierge_timers import Assistant

pytestmark = pytest.mark.usefixtures("signed_in")


@pytest.fixture
def hub(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> Assistant:
    app = make_app(**{"concierge.enabled": True, "concierge.cwd": tmp_path / "home"})
    return Assistant(app, tmux, tmp_path)


def _ask(hub: Assistant, method: str, path: str, body: dict[str, Any]) -> Any:
    answer = hub.client.request(method, f"/v1{path}", headers=hub.auth, json=body)
    assert answer.status_code < 300, answer.text
    return answer.json() if answer.content else None


def _groups(hub: Assistant) -> list[list[str]]:
    found = hub.client.get("/v1/chip-groups", headers=hub.auth).json()["groups"]
    return [group["sessions"] for group in found]


def _sets_all(hub: Assistant) -> None:
    at = f"/sessions/{hub.sid}"
    _ask(hub, "POST", f"{at}/pin", {"pinned": True})
    _ask(hub, "POST", f"{at}/hide", {"hidden": True})
    _ask(hub, "PUT", f"{at}/notify", {"level": "needs"})
    _ask(hub, "PUT", f"{at}/auto-read", {"auto_read": True})
    _ask(hub, "PUT", f"{at}/team", {"role": "front desk", "note": "Answers first", "project": "acme/office"})
    _ask(hub, "PATCH", at, {"name": "Ada"})
    group = {"id": "g1", "name": "Mine", "projects": [], "sessions": [hub.other, hub.sid], "roles": []}
    _ask(hub, "PUT", "/chip-groups", {"groups": [group]})


def _again(hub: Assistant, why: str) -> str:
    """Another takes its place; the one before."""
    concierge, old = hub.app.state.concierge, hub.sid
    if why == "restart":
        assert concierge.restart(old)[1]
    elif why == "upgrade":
        concierge.state.stamp = "how an older muxtower confined it"
        assert concierge.ensure()
    elif why == "setting":
        hub.app.state.feature_settings.change({"concierge.model": "opus"}, "phone")
        concierge._apply_changes()
    else:  # archived by itself, as its triggers' own test has it
        hub.app.state.directory.concierge_id = None
        hub.app.state.archiver.archive(old)
        assert concierge.ensure()
    hub.sid = concierge.session_id
    assert hub.sid != old
    return old


@pytest.mark.parametrize("why", ["restart", "upgrade", "setting", "archived"])
def test_what_the_owner_set_goes_on_with_the_one_in_its_place(hub: Assistant, why: str) -> None:
    _sets_all(hub)
    topics: list[str] = []
    hub.app.state.continuer.carry.changed = topics.append
    old = _again(hub, why)
    now = hub.directory.get(hub.sid)
    assert (now.pinned, now.hidden, now.notify, now.auto_read) == (True, True, "needs", True)
    assert (now.team_role, now.team_note, now.project, now.project_auto) == (
        "front desk", "Answers first", "acme/office", False
    )  # fmt: skip
    assert now.name == "Ada"
    assert _groups(hub) == [[hub.other, hub.sid]] and topics == ["chip-groups"]
    state = hub.app.state.concierge.store.load()
    assert state.handing == [] and state.settings_over == []
    assert hub.app.state.teams.kept(hub.sid).agent_id is None  # another conversation than the one before
    assert hub.directory.get(old).archived_at is not None and hub.app.state.sessions.repo.get(old) is None


def test_its_name_by_hand_is_its_title_too_and_stays_over_one_more_restart(hub: Assistant) -> None:
    _ask(hub, "PATCH", f"/sessions/{hub.sid}", {"name": "Ada"})
    for _ in range(2):
        _again(hub, "restart")
        assert hub.directory.get(hub.sid).name == "Ada"
    pane = [p for p in hub.tmux.panes.values() if is_concierge(p)][-1]
    assert "--remote-control=Ada" in pane.argv
    assert not hub.app.state.concierge.ensure()  # its name in Settings did not change: not started again for it


def test_a_name_changed_in_settings_wins_over_the_one_by_hand(hub: Assistant) -> None:
    _ask(hub, "PATCH", f"/sessions/{hub.sid}", {"name": "Ada"})
    hub.app.state.feature_settings.change({"concierge.name": "Front desk"}, "phone")
    hub.app.state.concierge._apply_changes()
    hub.sid = hub.app.state.concierge.session_id
    assert hub.directory.get(hub.sid).name == "Front desk"


def test_what_the_owner_changes_before_the_old_one_could_be_archived_stays(hub: Assistant) -> None:
    concierge, starts = hub.app.state.concierge, hub.app.state.concierge.starts
    _sets_all(hub)
    archive, old = starts.archive, hub.sid

    def refuses(_sid: str) -> None:
        raise Conflict("not now")

    starts.archive = refuses
    _again(hub, "restart")
    assert concierge.store.load().handing == concierge.store.load().settings_over == [old]
    assert hub.directory.get(hub.sid).pinned
    at = f"/sessions/{hub.sid}"
    _ask(hub, "POST", f"{at}/pin", {"pinned": False})
    _ask(hub, "PUT", f"{at}/team", {"role": "helper", "note": "", "project": "acme/office"})
    concierge.ensure()
    starts.archive = archive
    concierge.ensure()
    now = hub.directory.get(hub.sid)
    assert not now.pinned and now.team_role == "helper"
    assert concierge.store.load().handing == concierge.store.load().settings_over == []
    assert hub.app.state.sessions.repo.get(old) is None


@pytest.mark.parametrize("late", [False, True])
def test_an_answer_of_the_new_one_stays_unread(hub: Assistant, monkeypatch: pytest.MonkeyPatch, late: bool) -> None:
    """Handed over at once, or only after it answered; and one of the one before is not told as the new one's."""
    starts, marks = hub.app.state.concierge.starts, hub.marks
    marks.mark_unread(hub.sid)
    with monkeypatch.context() as patch:
        if late:
            patch.setattr(starts, "hand_on", lambda: None)
        _again(hub, "restart")
    assert not marks.get(hub.sid).marked_unread
    marks.turn_finished(hub.sid)
    starts.hand_on()
    assert hub.directory.get(hub.sid).unread


def test_settings_that_do_not_go_over_hold_up_nothing(
    hub: Assistant, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    tid = hub.makes(every=10)

    def breaks(*_: object) -> None:
        raise RuntimeError("the disk is full")

    monkeypatch.setattr(hub.marks, "carry", breaks)
    old = _again(hub, "restart")
    action = hub.get(tid).action
    assert isinstance(action, DeliverAction) and action.to == hub.sid
    assert hub.app.state.sessions.repo.get(old) is None and hub.app.state.concierge.state.handing == []
    assert "what the owner set on the concierge before" in caplog.text


def test_auto_approve_and_what_was_set_before_it_was_switched_off_stay_behind(hub: Assistant) -> None:
    concierge, repo = hub.app.state.concierge, hub.app.state.sessions.repo
    _sets_all(hub)
    record = repo.get(hub.sid)
    record.auto_approve = True
    repo.upsert(record)
    _again(hub, "restart")
    assert repo.get(hub.sid).auto_approve is False
    wanted, concierge.wanted = concierge.wanted, lambda: False
    assert concierge.ensure()
    concierge.wanted = wanted
    assert concierge.ensure()
    now = hub.directory.get(concierge.session_id)
    assert (now.pinned, now.hidden, now.team_role, now.name) == (False, False, None, "Concierge")
