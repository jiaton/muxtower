"""The concierge's triggers go on with the session that takes its place, however that came about, and end only when the
owner turns it off. Made-up data only."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.concierge.lifecycle import INSTRUCTIONS_FILE
from muxtower.concierge.prompt import INSTRUCTIONS
from muxtower.errors import Conflict
from muxtower.runtimes.models import AgentState
from muxtower.sessions.interrupted import resume_args
from muxtower.sessions.left_running import AgentProcess
from muxtower.triggers.models import DeliverAction, TriggerPatch
from muxtower.triggers.plans import EndReason, PausedBy, RunState
from tests.fakes import FakeTmux, is_concierge, mcp_bearer
from tests.test_concierge_timers import Assistant
from tests.test_terminal_closed import Table, _use

pytestmark = pytest.mark.usefixtures("signed_in")


@pytest.fixture
def hub(make_app: Callable[..., FastAPI], tmux: FakeTmux, tmp_path: Path) -> Assistant:
    app = make_app(**{"concierge.enabled": True, "concierge.cwd": tmp_path / "home"})
    return Assistant(app, tmux, tmp_path)


def _goes(hub: Assistant, way: str) -> None:
    """Its session is over; another has its place only after `hub.app.state.concierge.ensure`, but for a restart."""
    concierge, app = hub.app.state.concierge, hub.app
    if way == "restart":
        assert concierge.starts.relaunch("its new name")
    elif way == "archived":  # as it can be only before the first `ensure` of a daemon that started
        app.state.directory.concierge_id = None
        app.state.archiver.archive(hub.sid)
    else:  # its agent ended by itself: its record is gone, and nothing is kept under Archived
        app.state.sessions.forget(hub.sid)
        hub.said.pop(hub.sid, None)


def _takes_over(hub: Assistant) -> str:
    """The one before."""
    old, concierge = hub.sid, hub.app.state.concierge
    concierge.ensure()
    hub.sid = concierge.session_id
    hub.token = mcp_bearer([p for p in hub.tmux.panes.values() if is_concierge(p)][-1])
    assert hub.sid != old and concierge.state.handing == [] and hub.app.state.sessions.repo.get(old) is None
    return old


def _aim(hub: Assistant, tid: str) -> str:
    action = hub.get(tid).action
    assert isinstance(action, DeliverAction)
    return action.to


@pytest.mark.parametrize("way", ["restart", "archived", "ended"])
def test_its_triggers_go_on_with_the_one_in_its_place(hub: Assistant, way: str) -> None:
    own = hub.makes("own", every=10)
    paused = hub.makes("paused", every=60)
    owners = hub.timer(hub.sid, "owners", when={"kind": "every", "seconds": 3600})
    hub.calls("create_trigger", name="mail", instruction="Read it")
    hub.calls("create_trigger", name="asked", instruction="Read it")
    mail, asked = hub.store.by_name("mail"), hub.store.by_name("asked")
    hub.store.decide(mail.id, "approved", "phone")
    hub.turn(own, 10)
    hub.service.planner.change(paused, TriggerPatch(enabled=False), "phone")
    before = {t: hub.get(t) for t in (own, paused, owners)}
    count = len(hub.store.all())
    pushes = list(hub.pushes)
    _goes(hub, way)
    hub.at(12)  # the engine looks before another has its place
    old = _takes_over(hub)
    hub.at(13)
    for tid, was in before.items():
        now = hub.get(tid)
        assert isinstance(now.action, DeliverAction) and now.action.to == hub.sid
        assert (now.plan, now.enabled, now.paused_by, now.last_run) == (
            was.plan, was.enabled, was.paused_by, was.last_run
        )  # fmt: skip
    assert hub.get(paused).paused_by is PausedBy.OWNER and hub.pushes == pushes
    assert hub.store.by_name("mail").approval == hub.store.get(mail.id).approval
    assert hub.store.by_name("mail").approval.state == "approved"
    assert hub.store.get(asked.id).approval.state == "pending"  # it still waits for the owner
    assert len(hub.store.all()) == count and hub.calls("list_triggers").count("\n") == 3
    with hub.app.state.audit.db.connect() as conn:
        rows = conn.execute("SELECT actor, detail FROM audit_log WHERE action = 'trigger_reaim'").fetchall()
    assert {r["actor"] for r in rows} == {"concierge"} and len(rows) == 5
    assert all(r["detail"].endswith(f"{old} → {hub.sid}") for r in rows)
    hub.starts(own, 20)
    assert hub.runs(own)[-1][0] == 2 and hub.keys[-1].startswith("[trigger own] Run 2, planned 13:20.")


def test_a_run_typed_into_the_one_before_stays_there_and_one_that_waits_goes_over(hub: Assistant) -> None:
    going, waiting = hub.makes("going", every=10), hub.makes("waiting", every=10)
    hub.starts(going, 10)
    hub.shows(AgentState.BUSY, 6)
    assert hub.run(waiting).state is RunState.WAITING
    _goes(hub, "restart")
    _takes_over(hub)
    assert hub.result(going) == "not_known" and hub.run(waiting).state is RunState.WAITING
    typed = len([k for k in hub.keys if k.startswith("[trigger going] Run 1,")])
    hub.at(11)
    hub.tasks.deliver()
    assert hub.run(waiting).state is RunState.GOING and hub.run(waiting).session_id == hub.sid
    hub.shows(AgentState.BUSY, 6)
    hub.shows(AgentState.IDLE, 100)
    hub.starts(going, 20)
    assert len([k for k in hub.keys if k.startswith("[trigger going] Run 1,")]) == typed
    assert hub.keys[-1].startswith("[trigger going] Run 2,")


def test_what_a_stop_or_a_fault_cut_short_is_done_at_the_next_look(hub: Assistant) -> None:
    concierge, sessions = hub.app.state.concierge, hub.app.state.sessions
    tid, old, carry = hub.makes(every=10), hub.sid, concierge.starts.carry

    def breaks(_old: str, _new: str) -> None:
        raise RuntimeError("the disk is full")

    concierge.starts.carry = breaks
    assert concierge.starts.relaunch("its new name")
    assert concierge.session_id != old and sessions.repo.get(old) is not None  # not archived before it has worked
    assert concierge.store.load().handing == [old]  # on disk, beside the new one's id
    concierge.ensure()
    hub.at(1)
    assert hub.plan("check-ci").ended is None and _aim(hub, tid) == old
    concierge.starts.carry = carry
    archive = concierge.starts.archive

    def refuses(_sid: str) -> None:
        raise Conflict("not now")

    concierge.starts.archive = refuses
    concierge.ensure()
    assert _aim(hub, tid) == concierge.session_id
    concierge.starts.archive = archive
    _takes_over(hub)
    assert concierge.store.load().handing == []


def test_one_that_does_not_start_takes_nothing(hub: Assistant) -> None:
    concierge, tid = hub.app.state.concierge, hub.makes(every=10)
    concierge.starts.available = lambda _runtime: False
    assert not concierge.starts.relaunch("its new name")
    assert concierge.session_id == hub.sid and concierge.state.handing == []
    assert _aim(hub, tid) == hub.sid


def test_turned_off_its_timers_end(hub: Assistant) -> None:
    concierge, tid = hub.app.state.concierge, hub.makes(every=10)
    hub.calls("create_trigger", name="asked", instruction="Read it")
    concierge.wanted = lambda: False
    assert concierge.ensure()
    assert hub.store.by_name("asked").approval.state == "rejected"  # nothing asks the owner for it any more
    hub.at(1)
    assert hub.get(tid).plan.ended.why is EndReason.ARCHIVED  # type: ignore[union-attr]


def test_the_file_with_its_instructions_is_todays_for_one_that_is_resumed(
    hub: Assistant, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    concierge, sessions = hub.app.state.concierge, hub.app.state.sessions
    store, file = concierge.store, concierge.store.files_dir / INSTRUCTIONS_FILE
    record = sessions.repo.get(hub.sid)
    record.agent_id = "0b9f8a52-6a1c-4d3e-9f10-2a7c5e8d4b61"
    args = resume_args(record, sessions.runtime_of(record).config)
    assert f"--append-system-prompt-file={file}" in args  # started again with the same file
    file.write_text("what an older muxtower said")
    assert concierge.ensure() is False and concierge.session_id == hub.sid
    assert file.read_text() == INSTRUCTIONS and file.stat().st_mode & 0o777 == 0o600
    written: list[Any] = []
    monkeypatch.setattr(store, "write_private", lambda *a: written.append(a))
    concierge.ensure()
    assert written == []  # the same words: left alone

    def full(*_: Any) -> None:
        raise OSError("no space")

    file.write_text("older")
    monkeypatch.setattr(store, "write_private", full)
    assert concierge.ensure() is False and "could not update the concierge's instructions" in caplog.text


def test_a_session_continued_in_a_terminal_still_takes_its_typed_run_along(hub: Assistant) -> None:
    """There the conversation goes on, and with it the run's message."""
    old, new = hub.other, hub.sid
    tid = hub.timer(old, "check-site")
    hub.sid = old
    hub.starts(tid, 10)
    hub.app.state.continuer.carry.reaim(old, new)
    assert hub.run(tid).state is RunState.GOING and hub.run(tid).session_id == new


@pytest.mark.parametrize("to", ["its id", "concierge"])
def test_the_owners_trigger_for_outside_events_still_reaches_it(
    hub: Assistant, make_app: Callable[..., FastAPI], tmp_path: Path, to: str
) -> None:
    """The model changed, the concierge restarted, then muxtower itself: each time an event comes to the one there is,
    and the owner is not asked again."""
    spec = {
        "name": "mail",
        "instruction": "Read it",
        "action": {"kind": "deliver", "to": hub.sid if to == "its id" else to},
    }
    answer = hub.client.post("/v1/triggers", headers=hub.auth, json=spec)
    assert answer.status_code == 201, answer.text
    tid, concierge, app = answer.json()["trigger"]["id"], hub.app.state.concierge, hub.app

    def reaches_it(key: str) -> None:
        sent = len(hub.keys)
        event = {"name": "mail", "payload": {"id": key}}
        fired = TestClient(app).post("/v1/triggers/fire-by-name", headers=hub.auth, json=event)
        assert fired.json()["outcome"] == "delivered", fired.text
        app.state.team_tasks.deliver()
        assert len(hub.keys) == sent + 1 and key in hub.keys[-1] and "[trigger mail]" in hub.keys[-1]
        assert hub.to[-1] == app.state.concierge.session_id
        assert app.state.triggers.get(tid).approval.state == "approved"

    reaches_it("first")
    concierge.setting_changed("concierge.model", "opus")
    concierge._apply_changes()
    _takes_over(hub)
    reaches_it("after the model")
    assert concierge.restart(hub.sid)[1]
    _takes_over(hub)
    reaches_it("after its restart")
    app = _start_again(make_app, Table(), tmp_path, enabled=True)
    app.state.directory.send_if_no_dialog = hub.send
    reaches_it("after muxtower's")


# --- muxtower killed while one is archived (`Archiver.undo_cut_off`) -----------------------------------------


class Killed(BaseException):
    pass


def _cut_off(hub: Assistant, monkeypatch: pytest.MonkeyPatch, act: Callable[[], object]) -> None:
    """`act` archives one: it is written down, then the process is gone before its terminal closed."""
    sessions, store = hub.app.state.sessions, hub.app.state.archiver.archive_store

    def killed(*_: Any) -> None:
        raise Killed

    with monkeypatch.context() as patch:
        patch.setattr(sessions, "close", killed)
        patch.setattr(store, "delete", lambda _sid: None)
        with pytest.raises(Killed):
            act()


def _agents(hub: Assistant, app: FastAPI, table: Table) -> None:
    """Every session's agent has a process of its own, noted as the monitor would."""
    for n, (ref, pane) in enumerate(hub.tmux.panes.items()):
        pid = 7000 + n
        table.procs.setdefault(pid, (f"m{pid}", ("claude",), 0))
        pane.info = replace(pane.info, pid=pid)
        for record in app.state.sessions.repo.list():
            if (record.pane.socket, record.pane.pane_id) == ref:
                app.state.sessions.repo.note_agent_process(record.id, AgentProcess(pid, f"m{pid}").dump())


def _start_again(make_app: Callable[..., FastAPI], table: Table, folder: Path, enabled: bool) -> FastAPI:
    app = _use(make_app(**{"concierge.enabled": enabled, "concierge.cwd": folder / "home"}), table)
    with TestClient(app):
        pass
    app.state.concierge.ensure()
    return app


@pytest.mark.parametrize("off", [False, True])
def test_killed_while_one_is_archived_it_is_ended_at_the_next_start(
    hub: Assistant, make_app: Callable[..., FastAPI], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, off: bool
) -> None:
    """Replaced by another, or (`off`) turned off. Never two at work, and none once it is off."""
    table, concierge, old = Table(), hub.app.state.concierge, hub.sid
    _use(hub.app, table)
    tid = hub.makes(every=10)
    _agents(hub, hub.app, table)
    _cut_off(hub, monkeypatch, concierge.starts.stop if off else lambda: concierge.starts.relaunch("its new name"))
    _agents(hub, hub.app, table)
    kept = hub.app.state.archiver.archive_store.record
    new = concierge.state.session_id
    assert kept(old) is not None and (new == old) is off
    assert len([p for p in hub.tmux.panes.values() if is_concierge(p)]) == (1 if off else 2)

    app = _start_again(make_app, table, tmp_path, enabled=not off)
    left = [p.info.session_name for p in hub.tmux.panes.values() if is_concierge(p)]
    repo = app.state.sessions.repo
    assert app.state.archiver.archive_store.record(old) is not None and repo.get(old) is None
    if off:
        assert left == [] and app.state.concierge.state.session_id is None
        return
    assert app.state.concierge.state.session_id == new and app.state.concierge.state.handing == []
    assert left == [repo.get(new).tmux_session] and _aim(hub, tid) == new
    assert app.state.archiver.archive_store.record(new) is None
