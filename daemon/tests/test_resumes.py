"""Sessions the owner asked to resume after a usage limit (`sessions/resumes.py`): what the app is told of each, and
when a row goes. By a clock that goes by hand. Made-up data only."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.infra.db import Database
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.failures import failure_said, limit_said
from muxtower.sessions.fresh_start import FreshStartPhase
from muxtower.sessions.limits_over import continues_of
from muxtower.sessions.models import Continues, LimitWait, Session
from muxtower.sessions.resumes import Resumes
from muxtower.sessions.resumes_store import Resume, ResumesStore
from muxtower.subscriptions.models import PlanReport, Provider
from tests.test_limits_over import AT, MINUTE, START, limited

DUE = AT + 3 * MINUTE


def stuck(
    sid: str = "a", wait: LimitWait | None = "none", resets: datetime | None = AT, able: bool = True, **over: Any
) -> Session:
    """Its turn failed on a limit that resets at AT, and its computer can resume it."""
    found = limited(sid, wait=wait, at=over.pop("at", None), **over)
    assert found.pending is not None
    pending = found.pending.model_copy(update={"resets_at": resets})
    caps = found.capabilities.model_copy(update={"resumes_limit": able and not found.offline})
    return found.model_copy(update={"pending": pending, "capabilities": caps})


def at_work(session: Session, state: AgentState = AgentState.BUSY) -> Session:
    return session.model_copy(update={"state": state, "pending": None, "needs_attention": False})


def asked(session: Session, **over: Any) -> Resume:
    """Set at its reset, at the start."""
    row = Resume(session.id, session.name, session.node, START, AT, DUE, START)
    return replace(row, **over)


class Kept:
    def __init__(self, folder: Path) -> None:
        self.db = Database(folder / "db.sqlite")
        self.db.migrate()
        self.now, self.joined = START, False
        self.plan: datetime | None = None
        self.here: dict[str | None, bool] = {None: True, "mac": True}
        self.kept: dict[str | None, frozenset[str]] = {}
        self.restart()

    def restart(self) -> None:
        self.resumes = Resumes(ResumesStore(self.db), lambda: self.now, lambda _s: self.plan, lambda: self.joined)

    def says(self, session: Session) -> Continues | None:
        return self.resumes.continues(session, continues_of(session, self.now))

    def look(self, *sessions: Session) -> list[Resume]:
        self.resumes.follow(sessions, self.here, self.kept, self.resumes.count())
        after = self.resumes.rows()
        self.restart()
        assert self.resumes.rows() == after  # as it is kept
        return after


@pytest.fixture
def hub(tmp_path: Path) -> Kept:
    return Kept(tmp_path)


def word(said: Continues | None) -> tuple[Any, ...] | None:
    return None if said is None else (said.state, said.by, said.why, said.unseen, said.taps)


# --- offered --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("wait", ["none", "cancelled", "stopped", None])
def test_a_limit_with_a_time_is_offered(hub: Kept, wait: LimitWait | None) -> None:
    said = hub.says(stuck(wait=wait))
    assert word(said) == ("offered", "muxtower", None, False, ["at"])
    assert said is not None and (said.at, said.failed_since) == (AT, START)
    hub.now = AT
    assert word(hub.says(stuck(wait=wait))) == ("offered", "muxtower", None, False, ["now"])


@pytest.mark.parametrize(
    "session",
    [
        stuck(wait="looking"),
        stuck(resets=None),
        stuck(able=False),
        stuck(computer="mac", offline=True),
        stuck(computer="mac").model_copy(update={"offline": True}),
        at_work(stuck()),
        at_work(stuck(), AgentState.NEEDS_PERMISSION),
        stuck().model_copy(update={"archived_at": START}),
    ],
)
def test_nothing_is_offered(hub: Kept, session: Session) -> None:
    assert hub.says(session) is None


def test_another_failure_is_not_offered(hub: Kept) -> None:
    session = stuck()
    assert session.pending is not None and session.pending.error is not None
    error = session.pending.error.model_copy(update={"kind": ErrorKind.RATE_LIMITED})
    pending = session.pending.model_copy(update={"error": error})
    assert hub.says(session.model_copy(update={"pending": pending})) is None


def test_a_plan_that_says_later_counts(hub: Kept) -> None:
    hub.plan = AT + 60 * MINUTE
    hub.now = AT + MINUTE
    said = hub.says(stuck())
    assert said is not None and (said.at, said.taps) == (hub.plan, ["at"])
    hub.plan = AT - MINUTE
    said = hub.says(stuck())
    assert said is not None and (said.at, said.taps) == (AT, ["now"])


def test_its_agents_own_wait_is_shown_as_before_and_can_be_resumed_once_over(hub: Kept) -> None:
    waits, stale = stuck(wait="waits", at=AT), stuck(wait="stale", at=AT)
    assert word(hub.says(waits)) == ("waits", "agent", None, False, [])
    assert word(hub.says(stale)) == ("over", "agent", None, False, ["now"])
    hub.now = AT + 10 * MINUTE
    said = hub.says(waits)
    assert word(said) == ("over", "agent", None, False, ["now"]) and said is not None and said.failed_since == START
    assert word(hub.says(stuck(wait="waits", at=AT, able=False))) == ("over", "agent", None, False, [])
    away = stuck(wait="waits", at=AT, computer="mac", offline=True)
    assert word(hub.says(away)) == ("over", "agent", None, True, [])


def test_a_computer_of_a_hub_offers_nothing_itself(hub: Kept) -> None:
    hub.joined = True
    assert hub.says(stuck()) is None
    hub.resumes.put(asked(stuck()))
    assert hub.says(stuck()) is None
    hub.now = AT + 10 * MINUTE
    assert word(hub.says(stuck(wait="waits", at=AT))) == ("over", "agent", None, False, [])


# --- where a row stands --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("row", "after", "here", "away"),
    [
        ({}, 59.9, ("waits", None, ["cancel"]), ("waits", None, ["cancel"])),
        ({}, 72.9, ("waits", None, ["now", "cancel"]), ("waits", None, ["cancel"])),
        ({}, 73, ("over", None, ["now"]), ("over", None, ["cancel"])),
        ({"due_at": START, "at_once": True}, 9.9, ("waits", None, ["cancel"]), ("waits", None, ["cancel"])),
        ({"due_at": START, "at_once": True}, 10, ("over", None, ["now"]), ("over", None, ["cancel"])),
        ({"state": "typing", "typed_at": DUE}, 72.9, ("typing", None, []), ("typing", None, [])),
        ({"state": "typing", "typed_at": DUE}, 73, ("over", None, ["now"]), ("over", None, [])),
        ({"state": "typed", "typed_at": DUE}, 72.9, ("typing", None, []), ("typing", None, [])),
        ({"state": "typed", "typed_at": DUE}, 73, ("over", None, ["now"]), ("over", None, [])),
        ({"state": "not_known", "typed_at": DUE}, 99, ("not_known", None, []), ("not_known", None, [])),
        ({"state": "unsent", "typed_at": DUE}, 63.1, ("over", "unsent", []), ("over", "unsent", [])),
        ({"state": "unsent", "typed_at": DUE}, 9999, ("over", "unsent", []), ("over", "unsent", [])),
        ({"state": "late"}, 9999, ("over", "late", ["now"]), ("over", "late", [])),
    ],
)
def test_what_each_row_says(hub: Kept, row: dict[str, Any], after: float, here: Any, away: Any) -> None:
    hub.resumes.put(asked(stuck(computer="mac"), **row))
    hub.now = START + after * MINUTE
    for session, (state, why, taps) in ((stuck(computer="mac"), here), (stuck(computer="mac", offline=True), away)):
        said = hub.says(session)
        assert word(said) == (state, "muxtower", why, state == "over" and why != "unsent" and session.offline, taps)
        assert said is not None and said.failed_since == (START if taps else None)
        assert said.at == (START if row.get("due_at") == START else AT)
        needs = session.model_copy(update={"continues": said})
        assert Session.model_validate(needs.model_dump()).needs_you is (state in ("over", "not_known"))


def test_it_decides_over_what_its_agent_says(hub: Kept) -> None:
    """Resumed by a tap on the one whose agent did not go on."""
    session = stuck(wait="waits", at=AT)
    hub.now = AT + 11 * MINUTE
    hub.resumes.put(asked(session, due_at=hub.now, tapped_at=hub.now, at_once=True))
    assert word(hub.says(session)) == ("waits", "muxtower", None, False, ["cancel"])


def test_a_computer_that_cannot_any_more_offers_only_to_cancel(hub: Kept) -> None:
    hub.resumes.put(asked(stuck()))
    assert word(hub.says(stuck(able=False))) == ("waits", "muxtower", None, False, ["cancel"])


def test_a_dialog_over_it_is_what_shows(hub: Kept) -> None:
    hub.resumes.put(asked(stuck()))
    asks = at_work(stuck(), AgentState.NEEDS_PERMISSION)
    assert hub.says(asks) is None and len(hub.look(asks)) == 1
    away = asks.model_copy(update={"offline": True})
    assert word(hub.says(away)) == ("waits", "muxtower", None, False, ["cancel"])


def test_one_about_to_go_says_nothing_already(hub: Kept) -> None:
    hub.resumes.put(asked(stuck()))
    assert hub.says(at_work(stuck())) is None
    assert word(hub.says(stuck(since=START + 5 * MINUTE))) == ("offered", "muxtower", None, False, ["at"])


# --- when it goes --------------------------------------------------------------------------------------------


def test_it_stays_while_its_failure_stands(hub: Kept) -> None:
    row = asked(stuck())
    hub.resumes.put(row)
    for session in (stuck(), stuck(wait="cancelled"), stuck(wait="looking"), at_work(stuck(), AgentState.UNKNOWN)):
        assert hub.look(session) == [row]


@pytest.mark.parametrize("state", ["set", "typing", "typed", "not_known", "unsent", "late"])
@pytest.mark.parametrize(
    "session",
    [
        at_work(stuck()),
        at_work(stuck(), AgentState.IDLE),
        stuck().model_copy(update={"archived_at": START}),
        stuck().model_copy(update={"interrupted_at": START}),
        stuck().model_copy(update={"fresh_start": next(iter(FreshStartPhase))}),
        stuck(since=START + 2 * MINUTE),
        stuck(wait="waits", at=AT),
    ],
)
def test_it_goes_with_its_failure(hub: Kept, session: Session, state: Any) -> None:
    hub.resumes.put(asked(stuck(), state=state))
    assert hub.look(session) == []


def test_its_agents_own_wait_that_is_past_does_not_end_it(hub: Kept) -> None:
    session = stuck(wait="waits", at=AT)
    hub.now = AT + 10 * MINUTE
    row = asked(session, due_at=hub.now, tapped_at=hub.now, at_once=True)
    hub.resumes.put(row)
    assert hub.look(session) == [row]


def test_not_listed_any_more(hub: Kept) -> None:
    session = stuck(computer="mac")
    row = asked(session)
    hub.resumes.put(row)
    hub.here["mac"] = False
    assert hub.look() == [row]  # not known whether that list was whole
    hub.kept = {"mac": frozenset({"a"})}
    assert hub.look() == [row]
    hub.kept = {"mac": frozenset({"b"})}
    assert hub.look() == []
    hub.resumes.put(row)
    hub.here["mac"], hub.kept = True, {}
    assert hub.look() == []


def test_its_computer_taken_off_the_hub(hub: Kept) -> None:
    hub.resumes.put(asked(stuck(computer="mac")))
    del hub.here["mac"]
    assert hub.look(stuck(computer="mac", offline=True)) == []


def test_its_computer_offline_after_the_tap(hub: Kept) -> None:
    """It can resume none then, by what the hub shows of it: that keeps an offer from being made, and ends nothing."""
    here, away = stuck(computer="mac"), stuck(computer="mac", offline=True)
    row = asked(here)
    hub.resumes.put(row)
    hub.here["mac"] = False
    assert not away.capabilities.resumes_limit and hub.look(away) == [row]
    assert word(hub.says(away)) == ("waits", "muxtower", None, False, ["cancel"])
    hub.now = DUE + 10 * MINUTE
    assert hub.look(away) == [row] and word(hub.says(away)) == ("over", "muxtower", None, True, ["cancel"])


# --- the same failure told again, and its time ---------------------------------------------------------------


@pytest.mark.parametrize("seconds", [-60, -1, 1, 60])
def test_the_same_failure_told_by_a_second_source(hub: Kept, seconds: int) -> None:
    hub.resumes.put(asked(stuck()))
    since = START + timedelta(seconds=seconds)
    again = stuck(since=since)
    said = hub.says(again)
    assert word(said) == ("waits", "muxtower", None, False, ["cancel"])
    assert said is not None and said.failed_since == since  # by what stands now, which a tap is held to
    [row] = hub.look(again)
    assert row == asked(stuck(), failed_since=since)


@pytest.mark.parametrize(
    ("over", "state"),
    [
        ({"since": START + timedelta(seconds=61)}, "set"),
        ({"since": START + timedelta(seconds=30), "resets": AT + MINUTE}, "set"),
        *[
            ({"since": START + timedelta(seconds=30)}, state)
            for state in ("typing", "typed", "not_known", "unsent", "late")
        ],
    ],
)
def test_any_other_is_a_new_one(hub: Kept, over: dict[str, Any], state: Any) -> None:
    hub.resumes.put(asked(stuck(), state=state))
    assert hub.look(stuck(**over)) == []


def test_its_time_moves_with_its_plans_and_only_to_later(hub: Kept) -> None:
    hub.resumes.put(asked(stuck()))
    hub.plan = AT + 30 * MINUTE
    assert [row.due_at for row in hub.look(stuck())] == [AT + 33 * MINUTE]
    hub.plan = AT + 10 * MINUTE
    assert [row.due_at for row in hub.look(stuck())] == [AT + 33 * MINUTE]
    hub.plan = None
    assert [row.due_at for row in hub.look(stuck())] == [AT + 33 * MINUTE]


@pytest.mark.parametrize("over", [{"at_once": True}, {"state": "typed"}, {"state": "late"}])
def test_one_sent_off_or_gone_does_not_move(hub: Kept, over: dict[str, Any]) -> None:
    row = asked(stuck(), **over)
    hub.resumes.put(row)
    hub.plan = AT + 30 * MINUTE
    assert hub.look(stuck()) == [row]


def test_two_equal_times_do_not_say_that_it_goes_at_once(hub: Kept) -> None:
    hub.resumes.put(asked(stuck(), due_at=START))
    hub.plan = AT + 30 * MINUTE
    assert [row.due_at for row in hub.look(stuck())] == [AT + 33 * MINUTE]


def test_its_name_is_kept_for_when_it_is_not_listed(hub: Kept) -> None:
    hub.resumes.put(asked(stuck()))
    [row] = hub.look(stuck().model_copy(update={"name": "renamed"}))
    assert row.name == "renamed"


# --- as it is kept -------------------------------------------------------------------------------------------


def test_all_of_a_row_is_kept(hub: Kept) -> None:
    row = asked(
        stuck(computer="mac"),
        state="not_known",
        typed_at=DUE,
        told=frozenset({"blocked", "over"}),
        away_at=AT,
        at_once=True,
    )
    hub.resumes.put(row)
    hub.restart()
    assert hub.resumes.rows() == [row]


def test_a_state_of_a_newer_muxtower_is_one_that_types_nothing(hub: Kept) -> None:
    hub.resumes.put(asked(stuck()))
    with hub.db.transaction() as conn:
        conn.execute("UPDATE resumes SET state = 'later'")
    hub.restart()
    assert [row.state for row in hub.resumes.rows()] == ["not_known"]


def test_what_could_not_be_kept_has_not_happened(hub: Kept, monkeypatch: pytest.MonkeyPatch) -> None:
    hub.resumes.put(asked(stuck()))

    def full(*_: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(hub.resumes.store, "write", full)
    with pytest.raises(OSError, match="full"):
        hub.resumes.follow([at_work(stuck())], hub.here, hub.kept, 9)
    with pytest.raises(OSError, match="full"):
        hub.resumes.put(asked(stuck("b")))
    assert [row.session_id for row in hub.resumes.rows()] == ["a"]


# --- what others hear ----------------------------------------------------------------------------------------


def test_the_words() -> None:
    def said(state: Any) -> str | None:
        return limit_said(stuck().model_copy(update={"continues": Continues(state=state, by="muxtower", at=AT)}))

    offered = stuck().model_copy(update={"continues": Continues(state="offered", by="muxtower", at=AT)})
    assert said("offered") is None and "its usage limit is reached" in failure_said(offered)
    assert said("waits") == said("typing") and "continues by itself at" in str(said("waits"))


# --- in the app ----------------------------------------------------------------------------------------------


def test_the_list_offers_it_where_its_computer_can(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    session = stuck(since=datetime.now(AT.tzinfo), resets=datetime.now(AT.tzinfo) + 60 * MINUTE)
    said = app.state.directory._decorate(session).continues
    assert said is not None and said.state == "offered"
    assert app.state.directory._decorate(stuck(able=False)).continues is None


def test_the_plan_of_its_own_account_counts(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    now = datetime.now(AT.tzinfo)
    resets, until = now + 60 * MINUTE, now + 90 * MINUTE
    report = PlanReport(provider=Provider.CLAUDE, account="k1", observed_at=now, limited_until=until)
    app.state.plan_book.take("mac", [report.model_copy(update={"account_id": "work"})])
    session = stuck(since=now, resets=resets, computer="mac")
    other = app.state.directory._decorate(session).continues
    own = app.state.directory._decorate(session.model_copy(update={"account_id": "work"})).continues
    assert (other.at, own.at) == (resets, until)
