"""What a session started by a session would take over and cannot use there (`sessions/inherit.py`): the start is then
the one made without a starter, said in the answer, and what the call names is never changed. Made-up data."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.errors import Conflict, ConflictCode, Forbidden, Unavailable
from muxtower.infra.tmux import TmuxError
from muxtower.mcp.taking_over import ACCOUNT_CODES
from muxtower.sessions.models import Session
from tests.fakes import FakeTmux
from tests.start_rig import Starts, as_without_a_starter, essence, runtime

BYPASS, FULL = "bypassPermissions", "full-access"


@pytest.fixture
def starts(app: FastAPI, tmp_path: Path) -> Starts:
    return Starts(app, tmp_path)


LADDER = ["agent", "acceptEdits", BYPASS]


def test_a_mode_its_cli_dropped_is_not_taken_over_whatever_is_installed(starts: Starts) -> None:
    lead = starts.local("codex", "untrusted")  # a Codex that still has it
    answer = starts.start(lead)
    assert starts.asked[0].permission_mode is None
    assert "NOTE: your permission mode untrusted was not taken over (Codex 0.149.0 removed it)" in answer
    assert "not_taken_over=your permission mode untrusted" in starts.told[-1]["detail"]
    as_without_a_starter(starts, starts.asked[0], runtime="codex")
    starts.start(lead, permission_mode="untrusted")  # asked for: as ever, the start says whether it is there
    assert starts.asked[-1].permission_mode == "untrusted"


def test_a_mode_the_node_does_not_list_is_not_taken_over(starts: Starts) -> None:
    box = starts.node("build-box", runtime("claude-code", "plan", "default"))
    lead = starts.report(box, "s1", permission_mode="auto")
    assert "NOTE: your permission mode auto was not taken over (that machine does not have it)" in (
        starts.start(lead, machine=box)
    )
    as_without_a_starter(starts, starts.asked[0], machine=box)


def test_a_mode_the_hub_does_not_know_is_not_taken_over(starts: Starts) -> None:
    """A newer node's, or one of its own runtime file: it has no place in the order here, so it raises nothing."""
    box = starts.node("build-box", runtime("claude-code", "plan", "brandnew"), runtime("codex"))
    lead = starts.report(box, "s1", permission_mode="brandnew", account_id="work", auto_approve=True)
    answer = starts.start(lead, machine=box)
    assert "NOTE: your permission mode brandnew was not taken over (this hub does not know it)" in answer
    assert essence(starts.asked[0]) == ("claude-code", None, "work", box)  # the rest goes over
    starts.start(lead, machine=box, runtime="codex")
    assert essence(starts.asked[1]) == ("codex", None, None, box)
    for asked in ("plan", "default"):  # up to the owner's default
        assert "NOTE" not in starts.start(lead, machine=box, permission_mode=asked)
        assert starts.asked[-1].permission_mode == asked
    before = len(starts.asked)
    for asked in ("acceptEdits", BYPASS):
        with pytest.raises(Forbidden):
            starts.start(lead, machine=box, permission_mode=asked)
    assert len(starts.asked) == before


def test_an_unknown_mode_it_has_left_anyway_is_not_told_of(starts: Starts) -> None:
    box = starts.node("build-box", runtime("claude-code", "plan", "brandnew"))
    lead = starts.report(box, "s1", permission_mode="brandnew", left_mode=True)
    assert "NOTE" not in starts.start(lead, machine=box) and starts.asked[0].permission_mode is None


@pytest.mark.parametrize("fails", ["the starter's read", "tmux", "the node's report"])
def test_what_cannot_be_read_never_fails_a_start(starts: Starts, tmux: FakeTmux, fails: str) -> None:
    box = starts.node("build-box", runtime("codex"))
    lead, machine = starts.report(box, "s1", runtime="codex", permission_mode=FULL, account_id="work"), box
    state = starts.app.state
    if fails == "tmux":
        machine, finds, once = starts.tools.hub, tmux.finds, [TmuxError("no answer in 5 s")]

        def slow(socket: str, binary: str) -> str | None:
            if once:
                raise once.pop()
            return finds(socket, binary)

        tmux.finds = slow  # type: ignore[method-assign]
    elif fails == "the node's report":
        state.nodes.node(box).record.runtimes = ["odd"]
    else:
        find = state.directory.find

        def broken(sid: str) -> Session | None:
            if sid == lead:
                raise RuntimeError("store busy")
            return find(sid)

        state.directory.find = broken
    assert "NOTE: your settings could not be read (" in starts.start(lead, machine=machine)
    as_without_a_starter(starts, starts.asked[0], machine=machine)
    if fails == "the starter's read":  # what it runs in is not known: a mode asked for is held to the default
        with pytest.raises(Forbidden):
            starts.start(lead, machine=machine, runtime="codex", permission_mode=FULL)


@pytest.mark.parametrize("default", LADDER)
@pytest.mark.parametrize("its", [FULL, "full-auto", "on-request"])
@pytest.mark.parametrize("missing", ["not reported", "not available", "not on the hub", "not known to the hub"])
def test_a_runtime_the_other_machine_lacks_gives_the_usual_one(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, default: str, its: str, missing: str
) -> None:
    starts = Starts(make_app(launch={"mode": {"claude-code": default}}), tmp_path)
    box = starts.node("build-box", runtime("claude-code", "plan"), runtime("codex", its, available=False))
    if missing == "not reported":
        box = starts.node("gpu-box", runtime("claude-code", "plan"))
    away = starts.node("laptop", runtime("codex", its))
    name = "acme-agent" if missing == "not known to the hub" else "codex"
    lead = starts.report(away, "s1", runtime=name, permission_mode=its, account_id="work", auto_approve=True)
    machine = starts.tools.hub if "hub" in missing else box
    if missing == "not on the hub":
        tmux.missing.add("codex")
    child = starts.child(lead, machine=machine)
    assert starts.asked[0].runtime == "claude-code" and child.auto_approve is False
    as_without_a_starter(starts, starts.asked[0], machine=machine)
    assert f"NOTE: {name} is not there, so it runs claude-code" in starts.start(lead, machine=machine, name="other")
    with pytest.raises(Forbidden):  # its own mode raises nothing there
        starts.start(lead, machine=machine, permission_mode=BYPASS)


def test_a_runtime_named_is_tried_as_it_is(starts: Starts) -> None:
    lead = starts.local("codex")
    for box in (starts.node("build-box", runtime("claude-code", "plan")), starts.node("gpu-box")):
        starts.refusals = [Conflict("codex is not installed here")]
        with pytest.raises(Conflict, match="codex is not installed here"):
            starts.start(lead, machine=box, runtime="codex")
        assert starts.asked[-1].runtime == "codex"
    assert len(starts.asked) == 2


def test_a_machine_that_told_no_runtimes_gets_the_usual_one(starts: Starts) -> None:
    silent = starts.node("gpu-box")
    answer = starts.start(starts.local("codex", FULL, auto=True), machine=silent)
    assert "NOTE: it is not known whether gpu-box has codex, so it runs claude-code." in answer
    assert "is not there" not in answer
    as_without_a_starter(starts, starts.asked[0], machine=silent)


def test_the_prompt_is_checked_as_the_runtime_that_starts_takes_it(starts: Starts) -> None:
    """Codex runs no "/"-command an agent may not send that Claude Code would: the fallback's rules count."""
    seen: list[str] = []
    refuse = starts.tools._refuse_shell
    starts.tools._refuse_shell = lambda args, name: (seen.append(name), refuse(args, name))[1]
    box = starts.node("build-box", runtime("claude-code", "plan"))
    lead = starts.local("codex")
    starts.start(lead, prompt="hello")
    starts.start(lead, prompt="hello", machine=box)
    assert seen == ["codex", "claude-code"] == [r.runtime for r in starts.asked]


@pytest.mark.parametrize("where", ["here", "on a node"])
@pytest.mark.parametrize("its", [BYPASS, "plan", "acceptEdits"])
@pytest.mark.parametrize("code", sorted(ACCOUNT_CODES))
def test_an_account_that_cannot_be_used_gives_one_more_try_on_the_default_login(
    starts: Starts, code: ConflictCode, its: str, where: str
) -> None:
    box = starts.node("build-box")
    lead, machine = starts.report(box, "s1", permission_mode=its, account_id="work", auto_approve=True), box
    if where == "here":
        lead, machine = starts.local("claude-code", its, auto=True), starts.tools.hub
        find = starts.app.state.directory.find
        starts.app.state.directory.find = lambda sid: find(sid).model_copy(update={"account_id": "work"})
    starts.refusals = [Conflict("work login is missing", code=code)]
    answer = starts.start(lead, machine=machine)
    assert [r.account_id for r in starts.asked] == ["work", None]
    assert "NOTE: your account work could not be used (" in answer and "it runs on the Default login" in answer
    assert f"in the default permission mode, not your {its}" in answer
    sid = answer.split("(", 1)[1].split(")", 1)[0]
    assert starts.get(sid).auto_approve is True  # no mode: follows its starter
    assert "account=default" in starts.told[-1]["detail"] and "mode=default" in starts.told[-1]["detail"]
    as_without_a_starter(starts, starts.asked[1], machine=machine)


@pytest.mark.parametrize(
    "failure",
    [
        Conflict("claude exited while starting account work"),
        Conflict("no code at all"),
        Conflict("another account", code=ConflictCode.ACCOUNT_MISMATCH),
        Conflict("no folder", code=ConflictCode.DIRECTORY_MISSING),
        Unavailable("no answer"),
    ],
    ids=str,
)
def test_no_second_try_for_any_other_failure(starts: Starts, failure: Exception) -> None:
    box = starts.node("build-box")
    lead = starts.report(box, "s1", permission_mode=BYPASS, account_id="work")
    starts.refusals = [failure]
    with pytest.raises(type(failure), match=str(failure)):
        starts.start(lead, machine=box)
    assert len(starts.asked) == 1


def test_an_empty_account_is_refused_as_before(starts: Starts) -> None:
    with pytest.raises(Conflict) as refused:
        starts.start(starts.local(), account_id="")
    assert refused.value.response.code == ConflictCode.ACCOUNT_UNAVAILABLE and len(starts.asked) == 1


def test_no_second_try_for_an_account_that_was_named_or_none(starts: Starts) -> None:
    box = starts.node("build-box")
    lead = starts.report(box, "s1", permission_mode=BYPASS, account_id="work")
    plain = starts.report(box, "s2", permission_mode=BYPASS)
    for who, args in ((lead, {"account_id": "work"}), (lead, {"account_id": "default"}), (plain, {})):
        starts.asked.clear()
        starts.refusals = [Conflict("Default login is missing", code=ConflictCode.AGENT_LOGIN_MISSING)]
        with pytest.raises(Conflict, match="login is missing"):
            starts.start(who, machine=box, **args)
        assert len(starts.asked) == 1


def test_a_second_try_that_fails_too_names_both_reasons_the_account_first(starts: Starts) -> None:
    box = starts.node("build-box")
    lead = starts.report(box, "s1", account_id="work")
    for then in (Conflict("Default login is missing", code=ConflictCode.AGENT_LOGIN_MISSING), Unavailable("no answer")):
        starts.asked.clear()
        starts.refusals = [Conflict("work login is expired", code=ConflictCode.AGENT_LOGIN_EXPIRED), then]
        with pytest.raises(type(then)) as refused:
            starts.start(lead, machine=box)
        said = str(refused.value)
        assert 0 <= said.index("work login is expired") < said.index(str(then)) and len(starts.asked) == 2
        if isinstance(refused.value, Conflict):
            assert (
                refused.value.response.code == ConflictCode.AGENT_LOGIN_EXPIRED
            )  # what the agent can name to its owner


def test_a_mode_asked_for_is_never_changed_by_a_second_try(starts: Starts) -> None:
    box = starts.node("build-box")
    lead = starts.report(box, "s1", permission_mode=BYPASS, account_id="work")
    gone = Conflict("work login is missing", code=ConflictCode.AGENT_LOGIN_MISSING)
    for asked in (BYPASS, "auto"):  # allowed only by its starter's own mode: the refusal stands
        starts.asked.clear()
        starts.refusals = [gone]
        with pytest.raises(Conflict, match="work login is missing"):
            starts.start(lead, machine=box, permission_mode=asked)
        assert [r.permission_mode for r in starts.asked] == [asked]
    starts.asked.clear()
    starts.refusals = [gone]
    answer = starts.start(lead, machine=box, permission_mode="plan")  # allowed to anyone: kept
    assert [(r.permission_mode, r.account_id) for r in starts.asked] == [("plan", "work"), ("plan", None)]
    assert "default permission mode" not in answer


def test_what_follows_a_start_is_never_tried_again(starts: Starts) -> None:
    box = starts.node("build-box")
    lead = starts.report(box, "s1", account_id="work")

    def broken(*_: Any) -> None:
        raise Conflict("marks", code=ConflictCode.AGENT_LOGIN_MISSING)

    starts.tools._quiet = broken
    assert "NOTE: its notifications were not set (marks)" in starts.start(lead, machine=box)
    assert len(starts.asked) == 1


def test_a_login_missing_here_really_starts_one_session_on_the_default_login(
    make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux
) -> None:
    root = tmp_path / "work"
    root.mkdir()
    (root / "auth.json").write_text('{"OPENAI_API_KEY": "synthetic"}')
    starts = Starts(make_app(accounts=[{"id": "work", "runtime": "codex", "config_dir": root}]), tmp_path)
    tmux.launch_environment = {"CODEX_HOME": "/elsewhere"}  # the Default login is not looked into
    lead = starts.local("codex", FULL, account_id="work")
    assert starts.child(lead, name="first").account_id == "work"
    (root / "auth.json").unlink()
    panes = len(tmux.panes)
    child = starts.child(lead, name="second")
    assert (child.account_id, child.permission_mode) == (None, None)
    assert len(tmux.panes) == panes + 1
