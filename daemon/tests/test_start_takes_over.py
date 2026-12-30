"""What a session started by a session takes over (`sessions/inherit.py`), through start_session itself: by machine, by
runtime, for a mode asked for and for auto-approve. What cannot be used: `test_start_falls_back.py`. Made-up data."""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.approval.auto import AutoApprover
from muxtower.errors import Conflict, ConflictCode, Forbidden, Invalid, Unavailable
from muxtower.mcp.reach import starting_anywhere
from muxtower.mcp.session_tools import StartArgs
from muxtower.mcp.taking_over import ACCOUNT_CODES
from muxtower.sessions.models import Session, UpdateSession
from tests import screens
from tests.fakes import FakeTmux
from tests.start_rig import Starts, essence, runtime
from tests.test_inbox_mcp import _hub

BYPASS, FULL = "bypassPermissions", "full-access"


@pytest.fixture
def starts(app: FastAPI, tmp_path: Path) -> Starts:
    return Starts(app, tmp_path)


# --- by machine


def test_on_its_own_machine_all_four_go_over(starts: Starts) -> None:
    box = starts.node("build-box", runtime("codex", "on-request", FULL))
    lead = starts.report(box, "s1", runtime="codex", permission_mode=FULL, account_id="work", auto_approve=True)
    child = starts.child(lead, machine=box)
    assert essence(starts.asked[0]) == ("codex", FULL, "work", box)
    assert child.auto_approve is True


@pytest.mark.parametrize("where", ["from the hub", "to the hub", "between nodes"])
def test_on_another_machine_only_the_runtime_goes_over(starts: Starts, where: str) -> None:
    box = starts.node("build-box", runtime("codex", "on-request", FULL))
    other = starts.node("gpu-box", runtime("codex", "on-request", FULL))
    if where == "from the hub":
        lead, machine = starts.local("codex", FULL, auto=True), box
    else:
        lead = starts.report(box, "s1", runtime="codex", permission_mode=FULL, account_id="work", auto_approve=True)
        machine = other if where == "between nodes" else "hub"
        machine = starts.tools.hub if machine == "hub" else machine
    child = starts.child(lead, machine=machine)
    assert essence(starts.asked[0]) == ("codex", None, None, None if where == "to the hub" else machine)
    assert child.auto_approve is False
    before = len(starts.asked)
    with pytest.raises(Forbidden, match="owner's to choose"):  # nor may it ask for its own mode there
        starts.start(lead, machine=machine, permission_mode=FULL)
    with pytest.raises(Forbidden, match="above the default"):
        starts.start(lead, machine=machine, permission_mode="full-auto")
    assert len(starts.asked) == before


def test_the_account_goes_over_to_the_same_runtime_only(starts: Starts) -> None:
    box = starts.node("build-box")
    lead = starts.report(box, "s1", runtime="codex", permission_mode=FULL, account_id="work")
    starts.start(lead, machine=box, runtime="claude")  # by its binary, as a start takes it
    assert starts.asked[0].account_id is None and starts.asked[0].permission_mode == BYPASS
    starts.start(lead, machine=box, runtime="codex")
    assert starts.asked[1].account_id == "work"


# --- the mode


@pytest.mark.parametrize(
    ("its", "mode", "runtime_asked", "expected"),
    [
        ("claude-code", "plan", None, "plan"),
        ("claude-code", "acceptEdits", None, "acceptEdits"),
        ("claude-code", None, None, None),
        ("claude-code", BYPASS, "codex", FULL),
        ("codex", FULL, "claude-code", BYPASS),
        ("claude-code", "acceptEdits", "codex", None),
        ("codex", "full-auto", "claude-code", None),
        ("antigravity", "auto", None, "auto"),
        ("antigravity", "auto", "claude-code", None),
        ("claude-code", BYPASS, "antigravity", None),
    ],
)
def test_the_mode_left_out(
    starts: Starts, its: str, mode: str | None, runtime_asked: str | None, expected: str | None
) -> None:
    starts.start(starts.local(its, mode), runtime=runtime_asked)
    assert starts.asked[0].permission_mode == expected


def test_the_pair_is_read_from_the_shipped_file_only(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    folder = tmp_path / "config" / "runtimes"
    folder.mkdir(parents=True)
    (folder / "codex.toml").write_text(
        'name = "codex"\n[[permission_modes]]\nid = "full-auto"\nlabel = "Mine"\nargs = ["--mine"]\n'
        "unrestricted = true\n"
    )
    app = make_app()
    codex, claude = (app.state.sessions.runtimes[name] for name in ("codex", "claude-code"))
    assert (codex.unrestricted_mode, claude.unrestricted_mode) == (FULL, BYPASS)
    (folder / "codex.toml").write_text(
        f'name = "codex"\n[[permission_modes]]\nid = "{FULL}"\nlabel = "Mine"\nargs = ["--mine"]\ndangerous = true\n'
    )
    starts = Starts(make_app(), tmp_path)
    assert starts.app.state.sessions.runtimes["codex"].unrestricted_mode is None  # it starts otherwise now
    starts.start(starts.local("claude-code", BYPASS), runtime="codex")
    assert starts.asked[0].permission_mode is None


@pytest.mark.parametrize(
    ("default", "its", "asked", "allowed"),
    [
        ("agent", "acceptEdits", "acceptEdits", True),
        ("agent", "acceptEdits", "auto", False),
        ("agent", BYPASS, "auto", True),
        ("agent", BYPASS, BYPASS, True),
        ("agent", "plan", BYPASS, False),
        (BYPASS, "plan", BYPASS, False),  # the owner's default being bypass does not open it, as without a starter
        ("auto", "plan", "auto", True),  # its own mode never lowers the ceiling
        ("agent", "plan", "default", True),
    ],
)
def test_a_mode_asked_for(
    make_app: Callable[..., FastAPI], tmp_path: Path, default: str, its: str, asked: str, allowed: bool
) -> None:
    starts = Starts(make_app(launch={"mode": {"claude-code": default}}), tmp_path)
    lead = starts.local("claude-code", its)
    if allowed:
        starts.start(lead, permission_mode=asked)
        assert starts.asked[0].permission_mode == asked
    else:
        with pytest.raises(Forbidden):
            starts.start(lead, permission_mode=asked)
        assert starts.asked == []


def test_bypass_is_asked_for_across_the_pair_and_only_there(starts: Starts) -> None:
    starts.start(starts.local("claude-code", BYPASS), runtime="codex", permission_mode=FULL)
    assert starts.asked[0].permission_mode == FULL
    with pytest.raises(Forbidden, match="owner's to choose"):
        starts.start(starts.local("antigravity", "auto"), runtime="claude-code", permission_mode=BYPASS)
    with pytest.raises(Forbidden, match="owner's to choose"):
        starts.start(starts.local("claude-code", BYPASS), runtime="antigravity", permission_mode="auto")


@pytest.mark.parametrize(
    ("its", "mode", "word", "handed_on"),
    [
        ("claude-code", "plan", "acceptEdits", None),  # its plan was approved
        ("claude-code", "plan", "plan", "plan"),
        ("claude-code", "default", "auto", None),
        ("claude-code", "acceptEdits", "plan", None),
        ("claude-code", BYPASS, "default", None),
        ("claude-code", BYPASS, BYPASS, BYPASS),
        ("codex", FULL, "default", None),
        ("codex", FULL, "bypassPermissions", FULL),
        ("codex", "full-auto", "default", "full-auto"),
        ("codex", "full-auto", "bypassPermissions", "full-auto"),
    ],
)
def test_a_mode_it_has_left_is_not_handed_on(
    starts: Starts, its: str, mode: str, word: str, handed_on: str | None
) -> None:
    lead = starts.local(its, mode)
    starts.app.state.sessions.live_of(lead).mode_word = word
    assert "NOTE" not in starts.start(lead)
    assert starts.asked[0].permission_mode == handed_on


def test_a_mode_it_has_left_raises_nothing_nor_crosses_the_pair(starts: Starts) -> None:
    for its, asked in ((BYPASS, (BYPASS, "auto")), ("acceptEdits", ("acceptEdits",))):
        lead = starts.local("claude-code", its)
        starts.app.state.sessions.live_of(lead).mode_word = "default"
        starts.start(lead, runtime="codex")
        assert starts.asked[-1].permission_mode is None
        before = len(starts.asked)
        for mode in asked:
            with pytest.raises(Forbidden):
                starts.start(lead, permission_mode=mode)
        assert len(starts.asked) == before
        starts.start(lead, permission_mode="default")


def test_a_runtime_the_hub_does_not_know_goes_over_alone(starts: Starts) -> None:
    box = starts.node("build-box", runtime("acme-agent", "wild"))
    lead = starts.report(box, "s1", runtime="acme-agent", permission_mode="wild", account_id="work", auto_approve=True)
    child = starts.child(lead, machine=box)
    assert essence(starts.asked[0]) == ("acme-agent", None, None, box) and child.auto_approve is False
    with pytest.raises(Invalid, match="acme-agent"):  # nobody here can check it
        starts.start(lead, machine=box, permission_mode="wild")


# --- who hands nothing on


@pytest.mark.usefixtures("signed_in")
def test_the_concierge_hands_nothing_on(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux) -> None:
    app, _, _, _ = _hub(make_app, tmp_path, tmux)
    starts = Starts(app, tmp_path)
    concierge = app.state.directory.concierge_id
    assert concierge
    of = {"runtime": "codex", "permission_mode": FULL, "account_id": "work", "auto_approve": True}
    find = app.state.directory.find
    app.state.directory.find = lambda sid: find(sid).model_copy(update=of) if sid == concierge else find(sid)
    child = starts.child(concierge)
    assert essence(starts.asked[0]) == ("claude-code", None, None, None) and child.auto_approve is False
    with pytest.raises(Forbidden):
        starts.start(concierge, runtime="codex", permission_mode=FULL)


def test_a_device_and_a_trigger_start_as_ever(starts: Starts) -> None:
    starts.start(None)
    assert essence(starts.asked[0]) == ("claude-code", None, None, None)
    starts.tools.start_as(StartArgs(cwd=starts.cwd, permission_mode="plan"), "trigger nightly")
    assert essence(starts.asked[1]) == ("claude-code", "plan", None, None)


# --- a conversation resumed, and the Default login


def test_a_conversation_resumed_takes_the_mode_not_the_runtime_or_the_account(starts: Starts) -> None:
    box = starts.node("build-box")
    of: dict[str, Any] = {"account_id": "work", "auto_approve": True}
    lead = starts.report(box, "s1", runtime="claude-code", permission_mode="acceptEdits", **of)
    child = starts.child(lead, machine=box, resume="conv-1")
    assert essence(starts.asked[0]) == ("claude-code", "acceptEdits", None, box) and child.auto_approve is True
    codex = starts.report(box, "s2", runtime="codex", permission_mode=FULL, **of)
    starts.start(codex, machine=box, resume="conv-2")
    assert essence(starts.asked[1]) == ("claude-code", BYPASS, None, box)  # the runtime as ever, bypass by the pair


@pytest.mark.parametrize("code", sorted(ACCOUNT_CODES))
def test_its_own_account_failing_is_never_tried_without(starts: Starts, code: ConflictCode) -> None:
    box = starts.node("build-box")
    lead = starts.report(box, "s1", permission_mode=BYPASS, account_id="work")
    starts.refusals = [Conflict("home login is missing", code=code)]  # the account the conversation is known on
    with pytest.raises(Conflict, match="home login is missing"):
        starts.start(lead, machine=box, resume="conv-1")
    assert len(starts.asked) == 1


def test_default_is_the_default_login_for_a_new_session(starts: Starts) -> None:
    box = starts.node("build-box")
    lead = starts.report(box, "s1", permission_mode="acceptEdits", account_id="work")
    starts.start(lead, machine=box, account_id="default")
    assert essence(starts.asked[0]) == ("claude-code", "acceptEdits", None, box)


def test_default_with_a_conversation_resumed_is_refused_as_before(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    root = tmp_path / "work"
    root.mkdir()
    (root / "auth.json").write_text('{"OPENAI_API_KEY": "synthetic"}')
    app = make_app(accounts=[{"id": "work", "runtime": "codex", "config_dir": root}])
    starts = Starts(app, tmp_path)
    known = starts.local("codex", account_id="work")
    record = app.state.sessions.repo.get(known)
    record.agent_id = "conv-1"
    app.state.sessions.repo.upsert(record)
    panes = len(tmux.panes)
    for caller in (known, None):
        with pytest.raises(Conflict) as refused:
            starts.start(caller, runtime="codex", resume="conv-1", account_id="default")
        assert refused.value.response.code == ConflictCode.ACCOUNT_MISMATCH
        with pytest.raises(Conflict) as refused:
            starts.start(caller, runtime="codex", resume="conv-unknown", account_id="default")
        assert refused.value.response.code == ConflictCode.ACCOUNT_UNAVAILABLE
    assert len(tmux.panes) == panes and len(starts.asked) == 4  # nothing started, nothing tried twice


@pytest.mark.parametrize(
    ("its", "asked", "resumes"),
    [(None, "default", True), ("work", "default", False), ("work", "work", True), (None, "work", False)],
)
def test_default_with_an_archived_session(starts: Starts, its: str | None, asked: str, resumes: bool) -> None:
    box = starts.node("build-box")
    archived = starts.report(box, "old", account_id=its, archived_at=datetime.now(UTC))
    again: list[str] = []

    def resume(sid: str, _cwd: str | None) -> Session:
        again.append(sid)
        return starts.get(sid)

    starts.tools.resume_archived = resume
    if resumes:
        assert "again on" in starts.start(None, resume=archived, account_id=asked, cwd=None)
        assert again == [archived]
    else:
        with pytest.raises(Conflict) as refused:
            starts.start(None, resume=archived, account_id=asked, cwd=None)
        assert refused.value.response.code == ConflictCode.ACCOUNT_MISMATCH and again == []


# --- auto-approve


def test_auto_approve_is_its_starters_as_it_is_once_the_session_runs(starts: Starts) -> None:
    lead = starts.local(auto=True)
    marks: list[bool] = []
    quiet = starts.tools._quiet
    starts.tools._quiet = lambda sid, *rest: (marks.append(starts.get(sid).auto_approve), quiet(sid, *rest))[1]
    assert starts.child(lead).auto_approve is True
    assert marks == [True]  # before its notifications
    assert "auto-approve=on" in starts.told[-1]["detail"]

    starts.during = lambda: (starts.app.state.sessions.update(lead, UpdateSession(auto_approve=False)), None)[1]
    assert starts.child(lead, name="second").auto_approve is False


@pytest.mark.parametrize("read", ["fails", "gone", "archived"])
def test_auto_approve_stays_off_when_its_starter_cannot_be_read(starts: Starts, read: str) -> None:
    lead = starts.local(auto=True)
    find = starts.app.state.directory.find

    def later(sid: str) -> Session | None:
        if read == "fails":
            raise RuntimeError("store busy")
        return None if read == "gone" else find(sid).model_copy(update={"archived_at": datetime.now(UTC)})

    def during() -> None:
        starts.app.state.directory.find = later

    starts.during = during
    child = starts.child(lead)
    assert child.auto_approve is False


def test_auto_approve_that_cannot_be_set_is_said(starts: Starts) -> None:
    lead = starts.local(auto=True)
    update = starts.app.state.directory.update

    def broken(sid: str, patch: Any) -> Session:
        if patch.auto_approve:
            raise Unavailable("link lost")
        return update(sid, patch)

    starts.app.state.directory.update = broken
    answer = starts.start(lead)
    assert "NOTE: auto-approve was not turned on (link lost)." in answer
    assert "auto-approve=off" in starts.told[-1]["detail"]


# --- the same start, and a node asking its hub


def test_the_same_start_is_what_was_asked_not_what_came_of_it(starts: Starts) -> None:
    box = starts.node("build-box", runtime("codex"))
    lead = starts.local("codex")
    assert starts.start(lead, machine=box).startswith("Started")
    starts.app.state.nodes.node(box).record.runtimes = [runtime("claude-code")]  # its report changed in between
    assert starts.start(lead, machine=box).startswith("Already started")
    assert len(starts.asked) == 1


@pytest.mark.parametrize(("given", "sent"), [({}, None), ({"runtime": "codex"}, "codex")])
def test_a_node_leaves_out_a_runtime_that_was_left_out(given: dict[str, str], sent: str | None) -> None:
    asked: list[dict[str, Any]] = []

    def forward(_name: str, arguments: dict[str, Any], _sid: str | None) -> str:
        asked.append(arguments)
        return "Started web (s1)"

    starting_anywhere(lambda _: "here", forward, "build-box")(StartArgs(cwd="/srv", **given))
    assert asked[0].get("runtime", None) == sent and ("runtime" in asked[0]) is (sent is not None)


def test_a_trust_prompt_is_never_answered_for_a_child(starts: Starts, tmux: FakeTmux) -> None:
    child = starts.child(starts.local(auto=True))
    assert child.auto_approve is True
    pane = next(p for p in tmux.panes.values() if p.info.session_name == child.tmux_session)
    state = starts.app.state

    async def run() -> None:
        task = asyncio.create_task(AutoApprover(state.approvals, state.audit).run_loop(state.bus))
        await asyncio.sleep(0)
        pane.screen = screens.TRUST
        state.monitor.tick()
        await asyncio.sleep(0.6)
        task.cancel()

    asyncio.run(run())
    assert starts.get(child.id).state.value == "needs_trust" and pane.sent == []
