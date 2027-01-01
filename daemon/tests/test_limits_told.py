"""What goes out of the hub's word on a limit that is over (`sessions/limits_over.py`): on the session, as pushes, and
when those are taken away again. Made-up data only."""

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from muxtower.infra.bus import EventBus
from muxtower.nodes.link import NodeLink
from muxtower.nodes.protocol import PROTOCOL, Hello
from muxtower.notify.models import Subscribe
from muxtower.notify.repository import SqliteShownStore
from muxtower.notify.service import PushService
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.limit_rounds import LimitRounds, says_wait
from muxtower.sessions.models import NotifyLevel, PendingAction, Session
from tests.fakes import FakeTmux
from tests.test_limit_waits import Limited, soon, waiting
from tests.test_limits_over import AT, MINUTE, START, Hub, five, limited, working
from tests.test_nodes import nodes, report
from tests.test_push import SUB, FakeSender
from tests.test_push_levels import Subscriptions

ALONE = "The limit is over, and it has not continued."
ALONE_AWAY = "The limit is over. Its computer is offline, so it may have continued or not."


class Told(Hub):
    """The core with the loop's round and a push service on it, all by one clock."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch, **sub: Any) -> None:
        self.sender, self.marks, self.changes, self.joined = FakeSender(), None, 0, False
        self.lists = 0
        self.subs = Subscriptions(Subscribe(**{**SUB, "states": ["error"], **sub}))
        monkeypatch.setattr("muxtower.notify.service.time.time", lambda: self.now.timestamp())
        super().__init__(folder)

    def restart(self) -> None:
        super().restart()
        kept = SqliteShownStore(self.db)
        self.push = PushService(self.subs, self.sender, self, "hub", lambda _: True, kept)  # type: ignore[arg-type]
        self.rounds = LimitRounds(
            self.over, self.listing, lambda: self.here, lambda: self.kept, lambda: self.joined, self.changed, self.raw
        )
        self.push.notices = {"limit_over": lambda computer, at: self.rounds.settled(computer, at)}
        self.rounds.attach(self.push, lambda name: "Ada's laptop" if name == "mac" else name)

    def listing(self) -> list[Session]:
        self.lists += 1
        return list(self.sessions.values())

    def raw(self) -> bool:
        return any(says_wait(s) for s in self.sessions.values())

    def changed(self) -> None:
        self.changes += 1

    def find(self, sid: str) -> Session | None:
        found = self.sessions.get(sid)
        return found.model_copy(update={"continues": self.over.continues(found)}) if found else None

    def look(self) -> None:
        self.rounds.round()

    @property
    def sent(self) -> list[dict[str, Any]]:
        return [payload for _, wire in self.sender.sent if (payload := json.loads(wire))["kind"] != "clear"]

    def cleared(self) -> list[str]:
        before = len(self.sender.sent)
        self.push.clear_settled()
        return [key for _, wire in self.sender.sent[before:] for key in json.loads(wire)["settled"]]


@pytest.fixture
def hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Told:
    return Told(tmp_path, monkeypatch)


def away(hub: Told, *sessions: Session, minutes: float = 30) -> None:
    hub.put(*sessions)
    hub.after(5)
    hub.leaves("mac")
    hub.to(AT + minutes * MINUTE)


# --- what is sent --------------------------------------------------------------------------------------------


def test_one_by_itself_goes_under_its_session(hub: Told) -> None:
    hub.put(limited())
    hub.to(AT + 60 * MINUTE)
    [one] = hub.sent
    assert (one["kind"], one["session_id"], one["title"], one["body"]) == ("attention", "a", "name-a", ALONE)


def test_one_whose_computer_is_offline_names_it_and_has_the_computers_key(hub: Told) -> None:
    away(hub, limited(computer="mac"))
    [one] = hub.sent
    assert (one["kind"], one["computer"], one["session_id"]) == ("limit_over", "mac", "a")
    assert (one["title"], one["body"]) == ("name-a", ALONE_AWAY)
    assert "limit_over:mac" in hub.push._shown[next(iter(hub.push._shown))]


def test_several_name_the_computer_and_how_many(hub: Told) -> None:
    away(hub, *five())
    [one] = hub.sent
    assert (one["kind"], one["computer"], one["session_id"], one["title"]) == (
        "limit_over",
        "mac",
        None,
        "Ada's laptop",
    )
    assert one["body"] == (
        "The limit is over for 5 sessions. This computer is offline, so they may have continued or not."
    )


@pytest.mark.parametrize("left", [1, 3])
def test_after_it_is_back(hub: Told, left: int) -> None:
    away(hub, *five())
    done = [working(f"mac{n}", "mac") for n in range(left, 5)]
    hub.comes("mac", *done, *five(wait="stale")[:left])
    hub.after(5)
    last = hub.sent[-1]
    assert len(hub.sent) == 2
    if left == 1:
        assert (last["kind"], last["session_id"], last["title"]) == ("attention", "mac0", "name-mac0")
        assert last["body"] == ALONE
    else:
        assert (last["kind"], last["session_id"], last["title"]) == ("limit_over", None, "Ada's laptop")
        assert last["body"] == "The limit is over, and 3 sessions have not continued."


def test_a_session_muted_on_a_device_is_not_counted_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Told(tmp_path, monkeypatch, muted=["mac0", "mac1"])
    away(hub, *five())
    assert "for 3 sessions" in hub.sent[0]["body"]


@pytest.mark.parametrize("sub", [{"states": ["needs_permission"]}, {"muted": ["mac0"]}])
def test_a_device_that_wants_none_gets_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sub: dict[str, Any]
) -> None:
    hub = Told(tmp_path, monkeypatch, **sub)
    away(hub, five()[0])
    hub.put(limited("mac0"))
    assert hub.sent == []


def test_a_daemon_that_joined_a_hub_leaves_it_to_the_hub(hub: Told) -> None:
    hub.joined = True
    hub.put(limited())
    hub.to(AT + 60 * MINUTE)
    assert hub.sent == [] and hub.over.rows() == []


# --- the push for the failure itself --------------------------------------------------------------------------

FAILED = "turn failed: its usage limit is reached"


def fails(hub: Told, *sessions: Session) -> None:
    """As a source tells of a turn that failed: the word of its new state, then the list."""
    hub.sessions |= {s.id: s for s in sessions}
    for one in sessions:
        hub.here.setdefault(one.node, True)
        hub.push.notify(one.id)
    hub.look()


def bodies(hub: Told) -> list[str]:
    return [one["body"] for one in hub.sent]


def told_once(hub: Told) -> bool:
    return len(hub.sent) == 1 and FAILED in hub.sent[0]["body"]


def test_it_waits_for_the_screen_and_is_left_out_when_the_agent_goes_on(hub: Told) -> None:
    fails(hub, limited(wait="looking", at=None))
    hub.after(0.1)
    assert hub.sent == []
    hub.put(limited())
    hub.after(5)
    assert hub.sent == []


@pytest.mark.parametrize("word", ["none", "stopped", None])
def test_it_goes_with_any_other_word_once(hub: Told, word: Any) -> None:
    fails(hub, limited(wait="looking", at=None))
    hub.put(limited(wait=word, at=None))
    assert told_once(hub)
    hub.after(5)
    assert told_once(hub)


@pytest.mark.parametrize("left", [False, True])
def test_it_waits_15_seconds_at_most_by_the_hubs_clock(hub: Told, left: bool) -> None:
    fails(hub, limited(computer="mac", wait="looking", at=None))
    hub.after(14 / 60)
    assert hub.sent == [] and hub.rounds.next_look() == hub.now + timedelta(seconds=1)
    if left:  # its last word, and still one push
        hub.leaves("mac")
    hub.after(1 / 60)
    assert told_once(hub)
    hub.put(limited(computer="mac"))  # read after all: it counts as told for this failure
    hub.put(limited(computer="mac", wait="stopped", at=None))
    assert told_once(hub)


@pytest.mark.parametrize("word", ["none", None])
def test_one_that_waits_for_nothing_is_told_at_once(hub: Told, word: Any) -> None:
    fails(hub, limited(wait=word, at=None))
    assert told_once(hub)


def test_other_failures_go_at_once_whatever_is_said_of_them(hub: Told) -> None:
    other = limited(wait="looking", at=None)
    assert other.pending is not None and other.pending.error is not None
    other.pending.error.kind = ErrorKind.CONNECTION
    fails(hub, other)
    assert len(hub.sent) == 1


@pytest.mark.parametrize("restarted", [False, True])
@pytest.mark.parametrize(("word", "goes"), [("stopped", True), ("cancelled", False)])
def test_when_it_will_not_go_on_after_all(hub: Told, word: Any, goes: bool, restarted: bool) -> None:
    """Cancelled: the owner did it. Stopped: nobody was told of this failure yet."""
    fails(hub, limited())
    hub.after(5)
    if restarted:
        hub.restart()
    hub.put(limited(wait=word, at=None))
    hub.after(1)
    assert told_once(hub) if goes else hub.sent == []


def test_stopped_after_it_was_told_as_over_says_no_more(hub: Told) -> None:
    fails(hub, limited())
    hub.to(AT + 11 * MINUTE)
    assert bodies(hub) == [ALONE]
    hub.put(limited(wait="stopped", at=None))
    assert bodies(hub) == [ALONE]


def test_a_second_failure_that_stops_is_told_though_the_first_was(hub: Told) -> None:
    """By when it failed, not by "the same again"."""
    fails(hub, limited(wait="none", at=None))
    again = {"since": START + 30 * MINUTE, "at": None}
    fails(hub, limited(wait="looking", **again))  # type: ignore[arg-type]
    hub.put(limited(wait="stopped", **again))  # type: ignore[arg-type]
    assert [FAILED in body for body in bodies(hub)] == [True, True]


def test_one_told_by_another_word_first_counts_as_told(hub: Told) -> None:
    """Said to be rate limited, and told at once; then the lines are read."""
    first = limited(wait=None, at=None)
    assert first.pending is not None and first.pending.error is not None
    first.pending.error.kind = ErrorKind.RATE_LIMITED
    fails(hub, first)
    assert len(hub.sent) == 1
    hub.put(limited())
    hub.put(limited(wait="stopped", at=None))
    assert len(hub.sent) == 1


def test_stale_is_told_as_over_alone(hub: Told) -> None:
    fails(hub, limited(wait="stale"))
    hub.after(5)
    assert bodies(hub) == [ALONE]


def test_each_failure_has_its_own_15_seconds(hub: Told) -> None:
    fails(hub, limited(wait="looking", at=None))
    hub.after(14 / 60)
    fails(hub, limited(wait="looking", at=None, since=START + 30 * MINUTE))
    hub.after(14 / 60)
    assert hub.sent == []
    hub.after(1 / 60)
    assert told_once(hub)


def test_a_new_failure_in_the_place_of_one_held_is_told_once(hub: Told) -> None:
    """Between two looks: the source sees no new state, so it says no word of it."""
    fails(hub, limited())
    hub.put(limited(wait="none", at=None, since=START + 30 * MINUTE))
    hub.push.notify("a")
    assert told_once(hub)


def test_over_was_told_before_a_restart(hub: Told) -> None:
    fails(hub, limited())
    hub.to(AT + 11 * MINUTE)
    hub.restart()
    hub.put(limited(wait="stopped", at=None))
    assert bodies(hub) == [ALONE]


def test_one_not_listed_yet_after_a_restart_is_not_forgotten(hub: Told) -> None:
    fails(hub, limited(computer="mac"))
    hub.restart()
    hub.here["mac"] = False
    hub.sessions.clear()
    hub.look()
    hub.comes("mac", limited(computer="mac", wait="stopped", at=None))
    assert told_once(hub)


def test_a_turn_that_began_meanwhile_ends_what_was_held(hub: Told) -> None:
    fails(hub, limited(wait="looking", at=None))
    hub.put(working())
    hub.after(1)
    assert hub.sent == []


def test_a_dialog_over_it_neither_tells_nor_forgets_it(hub: Told) -> None:
    fails(hub, limited())
    asking = PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash")
    dialog = limited().model_copy(update={"state": AgentState.NEEDS_PERMISSION, "pending": asking})
    hub.put(dialog)
    assert hub.sent == []  # its own word tells of it, not this
    hub.put(limited(wait="stopped", at=None))
    assert told_once(hub)


def test_a_daemon_that_joined_a_hub_tells_its_own_devices_as_before(hub: Told) -> None:
    hub.joined = True
    fails(hub, limited(wait="looking", at=None))
    assert told_once(hub)


@pytest.mark.parametrize("word", ["looking", "waits"])
def test_pushes_turned_off_send_none(hub: Told, word: Any) -> None:
    quiet = {"notify": NotifyLevel.OFF}
    fails(hub, limited(wait=word, at=AT if word == "waits" else None).model_copy(update=quiet))
    hub.put(limited(wait="stopped", at=None).model_copy(update=quiet))
    hub.after(1)
    assert hub.sent == []


# --- stopped while its computer was away ------------------------------------------------------------------------

NOT_CONTINUED = "The limit is over, and {} sessions have not continued."


def stopped(*sessions: Session) -> list[Session]:
    """The same failures, as their computer has them now."""
    return [limited(s.id, s.node, "stopped", None) for s in sessions]


def comes_back(hub: Told, *sessions: Session) -> None:
    """As a node tells: each new word, then its list."""
    hub.here["mac"] = True
    fails(hub, *sessions)


@pytest.mark.parametrize("restarted", ["never", "before", "after"])
def test_all_stopped_on_the_return_are_told_in_one(hub: Told, restarted: str) -> None:
    fails(hub, *five())
    away(hub, *five())
    assert len(hub.sent) == 1
    comes_back(hub, *stopped(*five()))
    hub.after(1)
    assert len(hub.sent) == 1 and hub.cleared() == []
    if restarted == "before":
        hub.restart()
    hub.after(5)
    assert bodies(hub)[1:] == [NOT_CONTINUED.format(5)]
    if restarted == "after":
        hub.restart()
        hub.after(5)
    for n in range(5):
        assert hub.cleared() == []
        found = hub.find(f"mac{n}")
        assert found is not None and found.continues is None and found.needs_you
        hub.put(working(f"mac{n}", "mac"))
    assert hub.cleared() == ["limit_over:mac"] and len(hub.sent) == 2 and hub.over.rows() == []


def test_those_of_an_hour_apart_too(hub: Told) -> None:
    apart = [limited(f"mac{n}", "mac", at=AT + n * 60 * MINUTE) for n in range(3)]
    fails(hub, *apart)
    hub.leaves("mac")
    hub.to(AT + 4 * 60 * MINUTE)
    comes_back(hub, *stopped(*apart))
    hub.after(5)
    assert bodies(hub)[1:] == [NOT_CONTINUED.format(3)]


def test_awake_after_the_limit_and_before_the_ten_minutes(hub: Told) -> None:
    fails(hub, *five())
    hub.leaves("mac")
    hub.to(AT + 5 * MINUTE)
    comes_back(hub, *stopped(*five()))
    hub.after(5)
    assert bodies(hub) == [NOT_CONTINUED.format(5)]


def test_two_stopped_and_three_worked(hub: Told) -> None:
    fails(hub, *five())
    away(hub, *five())
    comes_back(hub, *stopped(*five()[:2]), *[working(f"mac{n}", "mac") for n in range(2, 5)])
    hub.after(5)
    assert bodies(hub)[1:] == [NOT_CONTINUED.format(2)]


def test_one_alone_goes_by_its_name(hub: Told) -> None:
    fails(hub, limited(computer="mac"))
    hub.leaves("mac")
    hub.to(AT + 30 * MINUTE)
    comes_back(hub, *stopped(limited(computer="mac")))
    hub.after(5)
    assert [(one["title"], one["body"]) for one in hub.sent] == [("name-a", ALONE_AWAY), ("name-a", ALONE)]
    assert hub.sent[-1]["settled"] == ["limit_over:mac"] and hub.cleared() == []  # its own stays
    hub.put(working("a", "mac"))
    assert hub.cleared() == ["a"]


def test_stopped_before_its_time_is_told_as_a_failure(hub: Told) -> None:
    """ "The limit is over" would be untrue."""
    fails(hub, limited(computer="mac"))
    hub.leaves("mac")
    hub.to(AT - 10 * MINUTE)
    comes_back(hub, *stopped(limited(computer="mac")))
    assert told_once(hub) and hub.over.rows() == []
    hub.after(5)
    assert told_once(hub)


def test_stopped_on_a_computer_that_was_there_is_told_at_once(hub: Told) -> None:
    fails(hub, limited(computer="mac"))
    hub.to(AT + 5 * MINUTE)
    hub.put(*stopped(limited(computer="mac")))
    assert told_once(hub) and hub.over.rows() == []


def test_stopped_and_offline_again_may_not_have_continued(hub: Told) -> None:
    fails(hub, limited(computer="mac"))
    away(hub, limited(computer="mac"))
    comes_back(hub, *stopped(limited(computer="mac")))
    hub.after(5)
    hub.leaves("mac")
    found = hub.find("a")
    assert len(hub.over.rows()) == 1 and found is not None and found.offline and found.continues is None


def test_stale_and_then_stopped_while_its_computer_settles(hub: Told) -> None:
    fails(hub, limited(computer="mac"))
    hub.leaves("mac")
    hub.to(AT + 5 * MINUTE)
    comes_back(hub, limited(computer="mac", wait="stale"))
    hub.after(1)
    hub.put(*stopped(limited(computer="mac")))
    assert hub.sent == []
    hub.after(5)
    assert bodies(hub) == [ALONE]


def test_a_new_failure_that_stopped_is_told_as_one(hub: Told) -> None:
    fails(hub, limited(computer="mac"))
    away(hub, limited(computer="mac"))
    comes_back(hub, limited(computer="mac", wait="stopped", at=None, since=AT + 20 * MINUTE))
    assert hub.over.rows() == [] and bodies(hub)[0] == ALONE_AWAY and FAILED in bodies(hub)[1]
    hub.after(5)
    assert len(hub.sent) == 2


@pytest.mark.parametrize("word", ["cancelled", "none"])
def test_the_other_words_end_it_on_the_return_as_before(hub: Told, word: Any) -> None:
    fails(hub, *five())
    away(hub, *five())
    comes_back(hub, *[limited(s.id, "mac", word, None) for s in five()])
    assert hub.over.rows() == []
    hub.after(5)
    assert NOT_CONTINUED.format(5) not in bodies(hub)


# --- when it is taken away ------------------------------------------------------------------------------------


def test_one_by_itself_stays_until_it_is_out_of_over(hub: Told) -> None:
    hub.put(limited(computer="mac"))
    hub.to(AT + 11 * MINUTE)
    assert hub.cleared() == []
    hub.leaves("mac")  # no "needs attention" then, and it stands all the same
    hub.after(5)
    assert hub.cleared() == []
    listed = hub.sessions.pop("a")  # nor is one that is not listed settled by that
    hub.restart()
    assert hub.cleared() == []
    hub.look()
    assert hub.cleared() == []
    hub.comes("mac", working(listed.id, "mac"))
    assert hub.cleared() == ["a"]


@pytest.mark.parametrize("restarted", [False, True])
def test_that_of_an_absence_goes_with_the_return_when_all_worked(hub: Told, restarted: bool) -> None:
    away(hub, *five())
    assert hub.cleared() == []
    if restarted:
        hub.restart()
        assert hub.cleared() == []
    hub.comes("mac", *[working(f"mac{n}", "mac") for n in range(5)])
    hub.after(1)
    assert hub.cleared() == []
    hub.after(2)
    assert hub.cleared() == ["limit_over:mac"] and len(hub.sent) == 1


@pytest.mark.parametrize("restarted", [False, True])
def test_that_after_the_return_stays_until_both_are_out_of_over(hub: Told, restarted: bool) -> None:
    away(hub, *five())
    hub.comes("mac", *[working(f"mac{n}", "mac") for n in range(2, 5)], *five(wait="stale")[:2])
    hub.after(5)
    assert len(hub.sent) == 2 and hub.cleared() == []
    if restarted:
        hub.restart()
        hub.after(5)
    hub.put(working("mac0", "mac"))
    assert hub.cleared() == []
    hub.put(working("mac1", "mac"))
    assert hub.cleared() == ["limit_over:mac"]


def test_one_told_before_the_absence_does_not_hold_the_absences(hub: Told) -> None:
    hub.put(limited("a", "mac"), limited("b", "mac", at=AT + 60 * MINUTE))
    hub.to(AT + 20 * MINUTE)
    hub.leaves("mac")
    hub.to(AT + 90 * MINUTE)
    hub.comes("mac", limited("a", "mac", "stale"), working("b", "mac"))
    hub.after(5)
    assert hub.cleared() == ["limit_over:mac"]  # "a" has its own, and keeps it


def test_by_who_needs_the_owner_not_by_the_sessions_state(hub: Told) -> None:
    """Offline and over: its state asks for nothing, and it needs the owner. While it waits: the other way round."""
    hub.put(limited(computer="mac"))
    hub.to(AT + 11 * MINUTE)
    hub.sessions["a"] = limited(computer="mac").model_copy(update={"offline": True, "needs_attention": False})
    assert hub.cleared() == []
    later = limited(computer="mac", at=hub.now + 60 * MINUTE)
    hub.put(later.model_copy(update={"needs_attention": True}))
    found = hub.find("a")
    assert found is not None and found.needs_attention and not found.needs_you
    assert hub.cleared() == ["a"]


def test_its_pushes_turned_off_since_the_look(hub: Told) -> None:
    hub.put(limited())
    hub.to(AT + 9 * MINUTE)
    hub.now = AT + 11 * MINUTE
    hub.sessions["a"] = hub.sessions["a"].model_copy(update={"notify": NotifyLevel.OFF})
    assert hub.push.notify_over("a") == 0 and hub.sent == []


def test_an_archived_one_says_nothing(hub: Told) -> None:
    hub.put(limited())
    hub.sessions["a"] = limited().model_copy(update={"archived_at": hub.now})
    found = hub.find("a")
    assert found is not None and found.continues is None


# --- on the session, and the loop -----------------------------------------------------------------------------


def test_the_session_says_it_and_the_clock_alone_changes_it(hub: Told) -> None:
    hub.put(limited())
    first = hub.changes
    hub.to(AT + 9 * MINUTE)
    assert hub.changes == first
    hub.to(AT + 11 * MINUTE)
    assert hub.changes == first + 1  # told to the apps once, with no word of a session


def test_when_to_look_next(hub: Told) -> None:
    assert hub.over.next_look() is None
    hub.put(limited(computer="mac"))
    assert hub.over.next_look() == hub.now + 2 * MINUTE  # its computer is there by then
    hub.after(3)
    assert hub.over.next_look() == AT + 10 * MINUTE
    hub.leaves("mac")
    hub.look()
    assert hub.over.next_look() == hub.now + 2 * MINUTE


def test_what_came_due_since_the_last_look_is_looked_at_at_once(hub: Told) -> None:
    """The clock passes it in the pause after a look, and no list changes."""
    hub.put(limited(computer="mac"))
    hub.to(AT + 10 * MINUTE - timedelta(seconds=1))
    hub.now += timedelta(seconds=3)
    assert hub.rounds._rest() == 0
    hub.look()
    assert bodies(hub) == [ALONE] and hub.rounds._rest() == 60
    hub.leaves("mac")
    hub.look()
    hub.now += 2 * MINUTE + timedelta(seconds=1)  # its computer counts as offline now
    assert hub.rounds._rest() == 0
    hub.look()
    assert hub.rounds._rest() == 60


def test_the_end_of_the_15_seconds_is_not_missed_either(hub: Told) -> None:
    fails(hub, limited(wait="looking", at=None))
    hub.now += timedelta(seconds=16)
    assert hub.rounds._rest() == 0 and hub.rounds.pause() == 1
    hub.look()
    assert told_once(hub) and hub.rounds._rest() == 60


def test_one_a_dialog_holds_back_does_not_make_it_spin(hub: Told) -> None:
    hub.put(limited())
    asking = PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash")
    hub.put(limited().model_copy(update={"state": AgentState.NEEDS_PERMISSION, "pending": asking}))
    hub.to(AT + 11 * MINUTE)
    assert hub.sent == [] and hub.rounds._rest() == 60 and hub.rounds.pause() == 5


# --- without a limit anywhere ---------------------------------------------------------------------------------


def test_no_list_is_made_while_there_is_no_limit(hub: Told) -> None:
    hub.put(working("a", "mac"), working("b"))
    before = hub.lists
    hub.after(60)
    assert hub.lists == before
    hub.put(limited("a", "mac", "stale"))  # its computer is known to be there: told at once, as one by itself
    assert hub.lists == before + 1
    assert [(one["kind"], one["body"]) for one in hub.sent] == [("attention", ALONE)]


@pytest.mark.parametrize("word", ["looking", "waits", "stale"])
def test_the_first_word_of_one_is_seen(hub: Told, word: Any) -> None:
    hub.put(working())
    before = hub.lists
    hub.put(limited(wait=word, at=None if word == "looking" else AT))
    assert hub.lists == before + 1


def test_a_list_is_made_as_long_as_there_is_a_row(hub: Told) -> None:
    hub.put(limited(computer="mac"))
    hub.leaves("mac")
    hub.sessions.clear()  # after a restart: nothing raw says it
    hub.restart()
    before = hub.lists
    hub.look()
    assert hub.lists == before + 1 and len(hub.over.rows()) == 1
    hub.comes("mac", working("a", "mac"))
    assert hub.over.rows() == [] and hub.lists == before + 2
    hub.look()
    assert hub.lists == before + 2


def test_the_end_of_over_reaches_the_apps(hub: Told) -> None:
    hub.put(limited())
    hub.to(AT + 11 * MINUTE)
    before = hub.changes
    hub.put(working())
    hub.look()
    assert hub.changes == before + 1


def test_a_first_wait_is_seen_raw_on_this_machine(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = Limited(app, tmux, tmp_path, monkeypatch)
    assert not app.state.limits.waiting()
    one.shows(waiting(soon()[0]))
    assert app.state.limits.waiting()


def test_a_first_wait_is_seen_raw_on_a_node(tmp_path: Path) -> None:
    hub, _, _ = nodes(tmp_path)
    name, _ = hub.claim("mac")
    hub.on_event(name, "sessions", [report(id="a1")])
    assert not hub.says_wait()
    raw = limited("a2").model_dump(mode="json")
    hub.on_event(name, "sessions", [report(id="a1"), raw])
    assert hub.says_wait()


def test_a_push_that_goes_late_is_shown_as_of_its_marking(hub: Told) -> None:
    """Devices that do not answer hold the pushes of a round: the one after the return still stands for its sessions."""
    away(hub, *five())
    tell = hub.push.notify_limits_over

    def late(*args: Any) -> int:
        hub.now += 2 * MINUTE
        return tell(*args)

    hub.push.notify_limits_over = late  # type: ignore[method-assign]
    hub.comes("mac", *[working(f"mac{n}", "mac") for n in range(2, 5)], *five(wait="stale")[:2])
    hub.after(3)
    assert len(hub.sent) == 2 and hub.cleared() == []
    hub.put(working("mac0", "mac"), working("mac1", "mac"))
    assert hub.cleared() == ["limit_over:mac"]


def test_through_the_app(app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    one = Limited(app, tmux, tmp_path, monkeypatch)
    said, at = soon()
    one.shows(waiting(said))
    found = app.state.directory.get(one.sid)
    assert found.state is AgentState.ERROR and found.needs_attention and not found.needs_you
    assert found.continues is not None and (found.continues.state, found.continues.at) == ("waits", at)
    app.state.limits.over.clock = lambda: at + timedelta(minutes=11)
    found = app.state.directory.get(one.sid)
    assert found.continues is not None and found.continues.state == "over" and found.needs_you
    app.state.limits.round()
    assert [row.session_id for row in app.state.limits.over.rows()] == [one.sid]


def test_something_held_offers_try_again(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = Limited(app, tmux, tmp_path, monkeypatch)
    one.shows(waiting(soon()[0]))
    assert not app.state.directory.get(one.sid).continues.holds
    app.state.team_tasks.others.append(lambda sid: sid == one.sid)
    assert app.state.directory.get(one.sid).continues.holds


def test_a_computer_is_there_once_its_list_came_over_this_link(tmp_path: Path) -> None:
    hub, _, _ = nodes(tmp_path)
    name, _ = hub.claim("mac")
    assert hub.reporting() == {"mac": False}
    hub.on_event(name, "sessions", [report(id="a1")])
    assert hub.reporting() == {"mac": False}  # a list, and no link
    hub.nodes[name].link = NodeLink.__new__(NodeLink)
    hub.nodes[name].link.closed = False  # type: ignore[union-attr, misc]
    assert hub.reporting() == {"mac": True}


async def test_a_new_link_is_not_there_until_its_own_list_came(tmp_path: Path) -> None:
    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("mac")
    link = NodeLink(name, lambda _frame: asyncio.sleep(0), lambda _code: asyncio.sleep(0))
    hub.take(name, link, Hello(name=name, version="1", protocol=PROTOCOL))
    hub.on_event(name, "sessions", [report(id="a1")])
    assert hub.reporting() == {"mac": True}
    hub.detach(name, link)
    assert hub.reporting() == {"mac": False}
    again = NodeLink(name, lambda _frame: asyncio.sleep(0), lambda _code: asyncio.sleep(0))
    hub.take(name, again, Hello(name=name, version="1", protocol=PROTOCOL))
    assert hub.nodes[name].online and hub.reporting() == {"mac": False}


def test_a_computer_linked_with_no_list_yet_loses_no_row(hub: Told) -> None:
    """Else a hub that just started takes its sessions for gone, and its marks with them."""
    away(hub, *five())
    hub.restart()
    hub.sessions.clear()  # linked again, and nothing listed: `reporting` is false then
    hub.after(1)
    assert len(hub.over.rows()) == 5 and all(row.away_at for row in hub.over.rows())


def test_the_hubs_own_machine_is_always_there(app: FastAPI) -> None:
    assert app.state.limits.here() == {None: True}


async def test_the_loop_looks_when_a_list_changes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub, bus = Told(tmp_path, monkeypatch), EventBus()
    monkeypatch.setattr("muxtower.sessions.limit_rounds.PAUSE", 0.01)
    task = asyncio.create_task(hub.rounds.run_loop(bus))
    await asyncio.sleep(0.05)
    hub.sessions["a"] = limited()
    bus.publish("sessions", None)
    for _ in range(100):
        if hub.over.rows():
            break
        await asyncio.sleep(0.02)
    task.cancel()
    assert [row.session_id for row in hub.over.rows()] == ["a"]


def test_levels_are_known_of_a_session_that_is_not_listed(app: FastAPI) -> None:
    app.state.directory.marks.set_notify("gone", NotifyLevel.OFF)
    level = app.state.limits.over.level
    assert (level("gone"), level("never-seen")) == (NotifyLevel.OFF, NotifyLevel.ALL)
