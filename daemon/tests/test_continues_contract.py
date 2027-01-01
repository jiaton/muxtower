"""What is told of a session that goes on by itself after its usage limit: the fields, who needs the owner, and what an
older or a newer muxtower makes of it. Made-up data only."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from muxtower.notify.models import PushPayload
from muxtower.notify.service import NOTICES, notice_key
from muxtower.runtimes.errors import ErrorKind
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import Continues, PendingAction, Session, TriggerAsk, TurnError
from tests.test_nodes import nodes
from tests.test_notify_text import session

AT = datetime(2027, 1, 4, 15, 45, tzinfo=UTC)


def limited(attention: bool = True, state: str | None = None, asks: bool = False) -> Session:
    error = TurnError(kind=ErrorKind.USAGE_LIMIT, since=AT, wait="waits", wait_until=AT)
    return session(state=AgentState.ERROR, pending=PendingAction(state=AgentState.ERROR, error=error)).model_copy(
        update={
            "needs_attention": attention,
            "continues": Continues(state=state, by="agent", at=AT) if state else None,  # type: ignore[arg-type]
            "trigger_approvals": [TriggerAsk(id="t", name="check-ci")] if asks else [],
        }
    )


@pytest.mark.parametrize(
    ("attention", "state", "asks", "needs"),
    [
        (True, None, False, True),  # as ever
        (False, None, False, False),
        (True, "waits", False, False),
        (False, "waits", False, False),
        (True, "waits", True, True),  # a trigger of its to approve: that needs them all the same
        (True, "over", False, True),
        (False, "over", False, True),  # its computer is offline
        (True, "offered", False, True),  # the failed turn needs them, as ever
        (False, "offered", False, False),
        (True, "typing", False, False),
        (True, "typing", True, True),
        (True, "blocked", False, True),
        (False, "blocked", False, True),
        (True, "not_known", False, True),
        (False, "not_known", False, True),
    ],
)
def test_who_needs_the_owner(attention: bool, state: str | None, asks: bool, needs: bool) -> None:
    found = limited(attention, state, asks)
    assert found.needs_you is needs and found.model_dump()["needs_you"] is needs
    assert (found.state, found.needs_attention) == (AgentState.ERROR, attention)  # both stay as they are


def test_all_of_it_goes_over_the_wire_and_back() -> None:
    found = limited(state="over")
    assert Session.model_validate_json(found.model_dump_json()) == found


def _told(**error: Any) -> TurnError:
    told = limited().model_dump(mode="json")
    told["pending"]["error"] |= error
    read = Session.model_validate(told).pending
    assert read is not None and read.error is not None
    return read.error


def test_a_word_of_a_newer_computer_reads_as_not_told() -> None:
    for word in ("looking", "waits", "none", "cancelled", "stopped", "stale"):
        assert _told(wait=word).wait == word
    for word in ("sleeps", "", 7, ["waits"], {"a": 1}):
        assert _told(wait=word).wait is None


def test_an_older_computer_tells_nothing_of_it() -> None:
    told = limited().model_dump(mode="json")
    del told["continues"], told["pending"]["error"]["wait"], told["pending"]["error"]["wait_until"]
    read = Session.model_validate(told)
    assert read.pending is not None and read.pending.error is not None
    assert (read.pending.error.wait, read.pending.error.wait_until, read.continues) == (None, None, None)
    assert read.needs_you


def resumed(**more: Any) -> dict[str, Any]:
    """As another muxtower lists one that ours resumes."""
    told = limited(state="waits").model_dump(mode="json")
    told["continues"] |= {"by": "muxtower", **more}
    return told


@pytest.mark.parametrize("state", ["offered", "waits", "typing", "blocked", "not_known", "over"])
def test_each_state_of_a_resume_goes_over_the_wire_and_back(state: str) -> None:
    read = Session.model_validate(resumed(state=state, taps=["now", "cancel"], failed_since=AT.isoformat()))
    assert read.continues is not None
    assert (read.continues.state, read.continues.by) == (state, "muxtower")
    assert (read.continues.taps, read.continues.failed_since) == (["now", "cancel"], AT)
    assert Session.model_validate_json(read.model_dump_json()) == read


def test_a_muxtower_from_before_resumes_says_no_reason_and_offers_no_tap() -> None:
    told = limited(state="over").model_dump(mode="json")
    for name in ("why", "taps", "failed_since"):
        del told["continues"][name]
    del told["capabilities"]["resumes_limit"]
    read = Session.model_validate(told)
    assert read.continues is not None
    assert (read.continues.why, read.continues.taps, read.continues.failed_since) == (None, [], None)
    assert not read.capabilities.resumes_limit


@pytest.mark.parametrize("word", ["draft", "menu", "unseen", "held"])
def test_what_stands_in_the_way_is_said(word: str) -> None:
    read = Session.model_validate(resumed(state="blocked", why=word)).continues
    assert read is not None and read.why == word


def test_too_late_is_said_of_one_that_is_over() -> None:
    read = Session.model_validate(resumed(state="over", why="late", taps=["now"]))
    assert read.continues is not None and read.continues.why == "late" and read.needs_you


@pytest.mark.parametrize("word", ["asleep", "", 7, ["draft"], {"a": 1}])
def test_a_reason_not_known_here_costs_only_the_reason(word: object) -> None:
    read = Session.model_validate(resumed(state="blocked", why=word))
    assert read.continues is not None
    assert (read.continues.state, read.continues.why) == ("blocked", None) and read.needs_you


@pytest.mark.parametrize(
    ("told", "taps"),
    [(["now", "later", "cancel"], ["now", "cancel"]), ([7, ["now"], "at"], ["at"]), (None, []), ("now", []), ({}, [])],
)
def test_a_tap_not_known_here_is_left_out(told: object, taps: list[str]) -> None:
    read = Session.model_validate(resumed(state="waits", taps=told)).continues
    assert read is not None and read.taps == taps


@pytest.mark.parametrize("more", [{"state": "sleeps"}, {"by": "somebody"}, {"at": None}])
def test_what_is_not_known_here_reads_as_none_of_it(more: dict[str, Any]) -> None:
    told = limited(state="waits").model_dump(mode="json")
    told["continues"] |= more
    read = Session.model_validate(told)
    assert read.continues is None and read.needs_you


def test_a_computers_own_word_on_it_is_not_taken(tmp_path: Path) -> None:
    """The hub alone says it, by its own clock."""
    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("mac")
    hub.on_event(name, "sessions", [limited(state="over").model_dump(mode="json")])
    [view] = source.views()
    assert view.continues is None and view.offline and not view.needs_you
    assert view.pending is not None and view.pending.error is not None and view.pending.error.wait == "waits"


@pytest.mark.parametrize("session_id", [None, "s1"])
def test_the_push_of_a_computer_has_a_key_of_its_own(session_id: str | None) -> None:
    """Else the one that names a session would take the place of that session's own."""
    assert "limit_over" in NOTICES
    assert notice_key("limit_over", session_id=session_id, computer="mac") == "limit_over:mac"
    told = {"client_ref": "hub", "daemon_name": "nas", "sent_at": 1.0, "title": "mac", "body": "over"}
    sent = PushPayload.model_validate({**told, "kind": "limit_over", "computer": "mac", "session_id": session_id})
    assert (sent.computer, sent.session_id) == ("mac", session_id)
