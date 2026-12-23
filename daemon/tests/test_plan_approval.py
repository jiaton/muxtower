"""Which choice of a plan Approve picks (`approval.plan`, a runtime's `[approve.plan]`): the kind the owner prefers, by
what the choice says and never by its place, else the manual one, else none."""

import asyncio
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.approval.auto import AutoApprover
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Option, PlanPick, load_runtimes
from muxtower.sessions.models import UpdateSession
from tests import codex_captures, screens
from tests import dialog_captures as captures
from tests.fakes import FakePane, FakeTmux

CLAUDE = load_runtimes(None)["claude-code"]
CODEX = load_runtimes(None)["codex"]
AUTO, MANUAL = "Yes, and use auto mode", "Yes, manually approve edits"
CHANGE = "Tell Claude what to change"
REAL = [captures.PLAN, captures.PLAN_PHONE]


def picked(labels: list[str], plan: PlanPick) -> str | None:
    options = [Option(key=str(n), label=label) for n, label in enumerate(labels, 1)]
    key = CLAUDE.choose_option(AgentState.PLAN_REVIEW, options, plan)
    return labels[int(key) - 1] if key else None


@pytest.mark.parametrize("screen", REAL)
def test_a_real_plan_gives_each_setting_its_own_choice(screen: str) -> None:
    found = CLAUDE.classify(screen)
    assert found.state == AgentState.PLAN_REVIEW
    assert [o.label.startswith(s) for o, s in zip(found.options, (AUTO, MANUAL, CHANGE), strict=True)] == [True] * 3
    assert CLAUDE.choose_option(found.state, found.options) == "1"
    assert CLAUDE.choose_option(found.state, found.options, "manual") == "2"


@pytest.mark.parametrize("screen", REAL)
@pytest.mark.parametrize("plan", ["auto", "manual"])
def test_the_real_plan_without_its_auto_choice_gives_the_manual_one(screen: str, plan: PlanPick) -> None:
    """As a managed machine with auto mode turned off might draw it (made from the capture, not captured)."""
    managed = screen.replace(f"❯ 1. {AUTO}", f"❯ 1. {MANUAL}").replace(f"  2. {MANUAL}", "  2. No, keep planning")
    found = CLAUDE.classify(managed)
    assert [o.label for o in found.options][:2] == [MANUAL, "No, keep planning"]
    assert CLAUDE.choose_option(found.state, found.options, plan) == "1"


def test_an_older_version_counts_auto_accept_as_auto() -> None:
    found = CLAUDE.classify(screens.PLAN)
    assert found.options[0].label == "Yes, and auto-accept edits"
    assert CLAUDE.choose_option(found.state, found.options) == "1"
    assert CLAUDE.choose_option(found.state, found.options, "manual") == "2"


@pytest.mark.parametrize(
    ("labels", "auto", "manual"),
    [
        ([CHANGE, MANUAL, AUTO], AUTO, MANUAL),  # another order
        (["Yes, auto-accept edits", MANUAL, AUTO], AUTO, MANUAL),  # auto mode before the older kind, wherever it is
        (["Yes, continue in auto mode", "Yes, approve each edit manually"], "Yes, continue in auto mode",
         "Yes, approve each edit manually"),  # reworded
        (["Yes, clear context and use auto mode", AUTO, MANUAL], AUTO, MANUAL),
        (["Yes, and bypass permissions", MANUAL], MANUAL, MANUAL),
        (["Yes, without auto mode", MANUAL], MANUAL, MANUAL),
        ([MANUAL, "Yes, use auto-mode"], "Yes, use auto-mode", MANUAL),  # spelled another way
        ([MANUAL, "Yes, in automatic mode"], "Yes, in automatic mode", MANUAL),
        # Named only to say it is not that: what is named before it counts.
        ([AUTO, f"{MANUAL} instead of auto mode"], AUTO, f"{MANUAL} instead of auto mode"),
        ([f"{MANUAL} instead of auto mode"], *[f"{MANUAL} instead of auto mode"] * 2),
        (["Yes, skip auto mode", MANUAL], MANUAL, MANUAL),
        ([MANUAL, "Yes, use auto mode instead of asking"], "Yes, use auto mode instead of asking", MANUAL),
        (["Yes, use auto mode rather than manually approve edits"],
         "Yes, use auto mode rather than manually approve edits", None),
        (["Yes, don't use auto mode", "Yes, turn off auto mode"], None, None),
        ([AUTO, CHANGE], AUTO, None),  # manual wanted, not offered: nothing is recommended, never the other kind
        (["Yes, go ahead", "No, keep planning"], None, None),  # neither kind
        (["No, manually approve edits in auto mode"], None, None),
    ],
)  # fmt: skip
def test_a_choice_is_told_by_what_it_says(labels: list[str], auto: str | None, manual: str | None) -> None:
    assert (picked(labels, "auto"), picked(labels, "manual")) == (auto, manual)


@pytest.mark.parametrize("plan", ["auto", "manual"])
def test_codex_plans_have_no_such_kinds_and_keep_their_pick(plan: PlanPick) -> None:
    plans = [s for s in vars(codex_captures).values() if isinstance(s, str) and "Implement this plan?" in s]
    asked = [f for f in map(CODEX.classify, [*plans, screens.CODEX_PLAN]) if f.state == AgentState.PLAN_REVIEW]
    assert asked
    for found in asked:
        key = CODEX.choose_option(found.state, found.options, plan)
        assert next(o.label for o in found.options if o.key == key).startswith("Yes, implement this plan")


def test_the_owners_own_list_wins_over_the_setting(tmp_path: Path) -> None:
    text = "name = \"claude-code\"\n[approve.prefer]\nplan_review = ['^Tell\\b']\n"
    (tmp_path / "claude-code.toml").write_text(text)
    mine = load_runtimes(tmp_path)["claude-code"]
    found = mine.classify(captures.PLAN)
    assert [mine.choose_option(found.state, found.options, p) for p in ("auto", "manual")] == ["3", "3"]


def _planning(app: FastAPI, tmux: FakeTmux) -> tuple[TestClient, str, FakePane]:
    _, token = app.state.tokens.create("phone")
    phone = TestClient(app, headers={"Authorization": f"Bearer {token}"})
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    pane.screen = captures.PLAN
    app.state.monitor.tick()
    return phone, phone.get("/v1/sessions").json()[0]["id"], pane


def test_the_setting_changes_a_waiting_plans_recommendation_and_what_approve_presses(
    app: FastAPI, tmux: FakeTmux
) -> None:
    phone, sid, pane = _planning(app, tmux)

    def recommended() -> str | None:
        value: str | None = phone.get(f"/v1/sessions/{sid}").json()["pending"]["recommended"]
        return value

    assert recommended() == "1"
    told = app.state.bus.told_at("sessions")
    rows = phone.patch("/v1/settings", json={"values": {"approval.plan": "manual"}}).json()["settings"]
    (row,) = (r for r in rows if r["key"] == "approval.plan")
    assert (row["value"], row["applies"], row["hub_only"]) == ("manual", "now", True)
    assert row["choice_labels"] == ["Auto mode", "Approve edits manually"]
    assert recommended() == "2"
    assert app.state.bus.told_at("sessions") > told  # the lists open now hear of it
    assert phone.post(f"/v1/sessions/{sid}/approve", json={}).json()["option"] == "2"
    assert pane.sent == [("key", "Down"), ("key", "Enter")]


def test_a_plan_with_neither_kind_is_never_approved_without_a_choice(app: FastAPI, tmux: FakeTmux) -> None:
    phone, sid, pane = _planning(app, tmux)
    pane.screen = captures.PLAN.replace(AUTO, "Yes, go ahead").replace(MANUAL, "Yes, slowly")
    app.state.monitor.tick()
    pending = phone.get(f"/v1/sessions/{sid}").json()["pending"]
    assert (pending["recommended"], len(pending["options"])) == (None, 3)
    assert phone.post(f"/v1/sessions/{sid}/approve", json={}).status_code == 409
    assert pane.sent == []


@pytest.mark.parametrize("plan", ["auto", "manual"])
def test_auto_approve_never_answers_a_plan(app: FastAPI, tmux: FakeTmux, plan: str) -> None:
    phone, sid, pane = _planning(app, tmux)
    phone.patch("/v1/settings", json={"values": {"approval.plan": plan}})
    app.state.directory.local.update(sid, UpdateSession(auto_approve=True))
    auto = AutoApprover(app.state.approvals, app.state.mcp.session_tools.audit)
    asyncio.run(auto._try(sid))
    assert pane.sent == []
    pane.screen = screens.PERMISSION
    app.state.monitor.tick()
    asyncio.run(auto._try(sid))
    assert pane.sent == [("key", "Down"), ("key", "Enter")]  # it is on: a permission is answered


def test_a_node_follows_what_its_hub_last_said(make_app: Callable[..., FastAPI], tmp_path: Path) -> None:
    node = make_app(state_dir=tmp_path / "node")
    hub, pick = node.state.hub, node.state.sessions.plan_pick
    assert pick() == "auto"  # never told (an older hub): its own setting
    hub._told("plan_approval", {"pick": "manual"})
    assert pick() == "manual"
    for unknown in ({"pick": "later"}, {}, None, {"pick": ["auto"]}):  # a newer hub's: what it said last stays
        hub._told("plan_approval", unknown)
    assert pick() == "manual"
    name, _ = node.state.nodes.claim("mac")
    refused = _phone(node).patch("/v1/settings", params={"node": name}, json={"values": {"approval.plan": "auto"}})
    assert refused.status_code == 400  # set on the hub


def _phone(app: FastAPI) -> TestClient:
    _, token = app.state.tokens.create("phone")
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})
