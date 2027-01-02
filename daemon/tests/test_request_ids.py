"""Every prompt has an id, and an answer that names one goes to that one alone: else 409, and no key. The other
side too: the same prompt keeps its id, so an answer meant for it is taken."""

from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.agent_text import call_id
from muxtower.errors import Conflict, ConflictCode
from muxtower.nodes.api import NodeApi
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import Classification
from muxtower.sessions.live import Effective, HookState, LiveSession
from muxtower.sessions.models import PendingAction, StateSource
from muxtower.sessions.request_ids import contradicts, with_id
from tests import dialog_captures, screens
from tests.fakes import FakeTmux, drawn_width
from tests.test_approval import OTHER, Clocked
from tests.test_news_widths import KINDS, capture
from tests.test_part_dialog import SHORT, A, bottom, permission

FIRST = screens.PERMISSION
BUILD = {"command": "rm -rf build/", "description": "Remove the build directory"}
TESTS = {"command": "npm test", "description": "Run the tests"}


class Waiting(Clocked):
    """An adopted session that asks, by its hook or on its screen alone, answered over the API."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, patch: pytest.MonkeyPatch, auth: dict[str, str]) -> None:
        super().__init__(app, tmux, patch)
        self.client, self.auth, self.url = TestClient(app), auth, f"/v1/sessions/{self.sid}"

    def asks(self, tool_input: dict[str, Any], tool: str = "Bash", event: str = "PermissionRequest") -> None:
        self.tell({"hook_event_name": event, "tool_name": tool, "tool_input": tool_input})

    def tell(self, body: dict[str, Any]) -> None:
        head = {"Authorization": "Bearer t", "X-Muxtower-Session": self.sid}
        assert self.client.post("/v1/hooks/claude-code", json=body, headers=head).status_code == 200

    def shows(self, screen: str, width: int | None = None) -> None:
        self.pane.screen, self.pane.width = screen, width
        self.look(1)

    @property
    def pending(self) -> dict[str, Any]:
        found: dict[str, Any] = self.client.get(self.url, headers=self.auth).json()["pending"]
        return found

    @property
    def id(self) -> str:
        found = self.pending["request_id"]
        assert isinstance(found, str) and found
        return found

    def answer(self, path: str, expected: str | None) -> int:
        body = {"expected": expected, **({"option": "1"} if path == "approve" else {})}
        said = self.client.post(f"{self.url}/{path}", json=body, headers=self.auth)
        if said.status_code == 409:
            self.code = said.json().get("code")
        return said.status_code


@pytest.fixture
def s(app: FastAPI, tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch, auth: dict[str, str]) -> Waiting:
    return Waiting(app, tmux, monkeypatch, auth)


WAYS = pytest.mark.parametrize("path", ["approve", "deny"])
HOOKED = pytest.mark.parametrize("hooked", [False, True], ids=["no hook", "its own hook"])


@WAYS
@HOOKED
def test_an_answer_for_one_that_was_answered_presses_nothing(s: Waiting, path: str, hooked: bool) -> None:
    if hooked:
        s.asks(BUILD)
    s.shows(FIRST)
    seen = s.id
    if hooked:
        s.tell({"hook_event_name": "PostToolUse", "tool_name": "Bash"})
        s.asks(TESTS)
    s.shows(OTHER)
    assert s.answer(path, seen) == 409 and s.pane.sent == []
    assert s.code == ConflictCode.REQUEST_CHANGED
    assert s.id != seen and s.answer(path, s.id) == 200 and s.pane.sent


@WAYS
@HOOKED
def test_the_screen_read_for_the_key_is_what_counts(s: Waiting, path: str, hooked: bool) -> None:
    """What was last known is still the first one; the pane shows the next."""
    first, other = (f"● Bash({c})\n{'─' * 80}\n" + t.split("\n", 2)[2] for c, t in (("a", FIRST), ("b", OTHER)))
    if hooked:
        s.asks(BUILD)
    s.shows(first)
    seen = s.id
    assert s.pending["tool_name"] == "Bash"
    s.pane.screen = other
    assert s.pending["request_id"] == seen
    assert s.answer(path, seen) == 409 and s.pane.sent == []
    s.look(1)
    assert "npm test" in s.pending["detail"] and s.answer(path, s.id) == 200


@WAYS
def test_an_answer_for_one_gone_presses_nothing(s: Waiting, path: str) -> None:
    s.shows(FIRST)
    seen = s.id
    s.pane.screen = screens.BUSY
    assert s.answer(path, seen) == 409 and s.code == ConflictCode.REQUEST_CHANGED
    s.look(5)
    assert s.answer(path, seen) == 409 and s.code == ConflictCode.REQUEST_CHANGED and s.pane.sent == []


@WAYS
def test_an_answer_that_names_none_is_taken_as_before(s: Waiting, path: str) -> None:
    s.shows(FIRST)
    s.pane.screen = OTHER
    assert s.answer(path, None) == 200 and s.pane.sent


def test_the_whole_call_makes_the_id(s: Waiting) -> None:
    edit = {"file_path": "made.txt", "old_string": "one", "new_string": "two"}
    long = "x" * 5000
    calls = [
        (edit, "Edit"), ({**edit, "new_string": "three"}, "Edit"), (edit, "Other"),
        ({"command": long + "1"}, "Bash"), ({"command": long + "2"}, "Bash"),
        ({"plan": "Step one"}, "ExitPlanMode"), ({"plan": "Step two"}, "ExitPlanMode"),
    ]  # fmt: skip
    ids = []
    for tool_input, tool in calls:
        s.asks(tool_input, tool)
        ids.append(s.id)
        s.asks(tool_input, tool)  # told twice, or asked again in the same words
        assert s.id == ids[-1]
    assert len(set(ids)) == len(calls)


def test_a_plan_told_twice_has_one_id(s: Waiting) -> None:
    s.asks({"plan": "Step one"}, "ExitPlanMode", "PreToolUse")
    first = s.id
    s.asks({"plan": "Step one"}, "ExitPlanMode")
    assert s.id == first


@WAYS
def test_options_that_come_after_the_hook_change_nothing(s: Waiting, path: str) -> None:
    s.asks(BUILD)
    seen = s.id
    assert s.pending["options"] == []
    s.shows(FIRST)
    assert s.pending["options"] and s.id == seen
    assert s.answer(path, seen) == 200


@WAYS
def test_a_screen_read_before_its_hook_costs_one_refusal_at_most(s: Waiting, path: str) -> None:
    s.shows(FIRST)
    seen = s.id
    s.asks(BUILD)
    assert s.answer(path, seen) in (200, 409)
    s.pane.sent.clear()
    assert s.answer(path, s.id) == 200


@pytest.mark.parametrize("widths", [(120, 45), (45, 120)])
@pytest.mark.parametrize("kind", list(KINDS))
@HOOKED
def test_a_pane_of_another_width_keeps_the_id(s: Waiting, kind: str, widths: tuple[int, int], hooked: bool) -> None:
    tool, asked, *_ = KINDS[kind]
    if hooked:
        s.asks(asked, tool)
    told = s.id if hooked else None
    s.shows(capture(kind, widths[0]), widths[0])
    seen = s.id
    assert told in (None, seen)  # what is drawn is the hook's own, however it is drawn
    s.pane.screen, s.pane.width = capture(kind, widths[1]), widths[1]
    assert s.answer("deny", seen) == 200  # resized, and not read again yet
    for width in (widths[1], widths[0]):
        s.shows(capture(kind, width), width)
        assert s.id == seen


def test_a_search_drawn_in_other_words_keeps_its_id(s: Waiting) -> None:
    both = dialog_captures.SEARCH, dialog_captures.SEARCH_PHONE
    ids = []
    for screen in both * 2:
        s.shows(screen, drawn_width(screen))
        ids.append(s.id)
    assert len(set(ids)) == 1


def test_a_dialog_whose_top_goes_off_the_screen_keeps_its_id(s: Waiting) -> None:
    s.shows(A, 48)
    seen = s.id
    s.shows(bottom(A, SHORT), 48)
    assert s.id == seen and s.answer("approve", seen) == 200
    s.shows(permission("make release", "echo done"), 48)  # ends as the last did
    assert s.id != seen


def test_it_keeps_its_id_while_other_tools_report(s: Waiting) -> None:
    s.asks(BUILD)
    s.shows(FIRST)
    seen = s.id
    s.tell({"hook_event_name": "PostToolUse", "tool_name": "Read"})
    s.look(0.5)
    assert s.look(5) == "needs_permission"
    assert s.id == seen and s.answer("approve", seen) == 200


@WAYS
@HOOKED
def test_a_restart_keeps_the_id(s: Waiting, path: str, hooked: bool) -> None:
    if hooked:
        s.asks(BUILD)
    s.shows(FIRST)
    seen = s.id
    s.app.state.sessions.live.clear()
    s.look(1)
    assert s.id == seen
    assert s.answer(path, seen) == 200


def test_one_stored_before_it_had_an_id_gets_one_that_stays(s: Waiting) -> None:
    live = s.app.state.sessions.live[s.sid]
    live.hook = HookState(AgentState.NEEDS_PERMISSION, at=live.screen.since + 1, tool_name="Bash", detail="make one")
    s.look(1)
    first = s.id
    s.look(1)
    assert s.id == first


def test_a_notice_alone_has_an_id(s: Waiting) -> None:
    notice = {"hook_event_name": "Notification", "notification_type": "permission_prompt", "message": "It asks"}
    s.tell(notice)
    seen = s.id
    assert seen
    s.shows(FIRST)
    first = s.id
    s.shows(OTHER)
    assert s.id != first


@pytest.mark.parametrize("screen", [screens.TRUST, screens.QUESTION, screens.PLAN, screens.DIALOG_RESUME])
def test_what_only_the_screen_tells_has_one_too(s: Waiting, screen: str) -> None:
    s.shows(screen)
    seen = s.id
    s.look(1)
    assert s.id == seen and s.answer("approve", seen) == 200


def test_a_node_refuses_another_over_its_link(s: Waiting) -> None:
    s.shows(FIRST)
    seen = s.id
    s.pane.screen = OTHER
    api = NodeApi(s.app.state.directory, None, None, None, s.app.state.audit, None)  # type: ignore[arg-type]
    for method in ("approve", "restricted_approve", "deny"):
        with pytest.raises(Conflict) as refused:
            api.handle(method, {"session_id": s.sid, "expected": seen, **({} if method == "deny" else {"option": "1"})})
        assert refused.value.response.code == ConflictCode.REQUEST_CHANGED
    assert s.pane.sent == []
    s.look(1)
    api.handle("approve", {"session_id": s.sid, "expected": s.id, "option": "1"})
    assert s.pane.sent


def drawn(tool: str, *lines: str) -> str:
    """A permission with its call above it, as Claude Code draws it: the tool is read off that line."""
    asked = "".join(f"   {line}\n" for line in lines)
    return f"● {tool}(…)\n{'─' * 80}\n {tool} command\n\n{asked}\n" + FIRST[FIRST.index(" Do you want") :]


SAME = [
    ("Write", {"file_path": "/home/ada/shop/new.txt", "content": "x"}, ["Create file new.txt", "1 x"]),
    (
        "Bash",
        {"command": "cat > a.txt <<'EOF'\nlong ❯ line │ one\nEOF"},
        ["cat > a.txt <<'EOF'", "long line one", "EOF"],
    ),
    ("Bash", {"command": "make a && make b"}, ["make a … +3 lines"]),
    ("Fetch", {"url": "https://example.com/"}, ["Claude wants to fetch content"]),
    ("Note", {"text": "a made-up note"}, ['text: "a made-up note"']),
    ("Bash", {"command": "x" * 5000}, ["xxx"]),
]


@pytest.mark.parametrize(("tool", "asked", "lines"), SAME)
def test_a_call_drawn_in_other_words_is_still_the_hook_s(
    s: Waiting, tool: str, asked: dict[str, Any], lines: list[str]
) -> None:
    s.asks(asked, tool)
    seen, said = s.id, s.pending["detail"]
    s.shows(drawn(tool, *lines))
    assert s.app.state.sessions.live[s.sid].screen.classification.tool_name == tool
    assert (s.id, s.pending["detail"]) == (seen, said)
    assert s.answer("approve", seen) == 200


@WAYS
def test_two_asked_at_once_and_drawn_the_other_way_round(s: Waiting, path: str) -> None:
    """The hooks told of one, then of the other; the first is drawn: it is what is shown, and what is answered."""
    s.asks(BUILD)
    s.asks(TESTS)
    told = s.id
    s.shows(drawn("Bash", "rm -rf build/", "Remove the build directory"))
    assert "rm -rf build/" in s.pending["detail"] and s.id != told
    assert s.answer(path, told) == 409 and s.pane.sent == []
    assert s.answer(path, s.id) == 200
    s.pane.sent.clear()
    s.shows(drawn("Bash", "npm test", "Run the tests"))
    assert s.pending["detail"] == "npm test" and s.answer(path, s.id) == 200


def whole(detail: str, state: AgentState = AgentState.NEEDS_PERMISSION, **other: Any) -> Classification:
    asks = ("".join(detail.split()), "Doyouwanttoproceed?")
    told: dict[str, Any] = {"rule": "permission", "tool_name": "Bash", "detail": detail, "asks": asks, **other}
    return Classification(state, **told)


@pytest.mark.parametrize(
    ("detail", "shown", "another"),
    [
        ("make build", whole("make release"), True),
        ("make build", whole("make build"), False),
        ("make build", whole("make release", tool_name="Edit"), False),  # of another tool: its name may be drawn so
        ("make build", whole("make release", AgentState.PLAN_REVIEW), False),
        ("make build", whole("make release", part=True), False),
        ("make build", whole("make release", cut=True), False),
        ('{"path": "notes"}', whole("make release"), False),  # an input with nothing of its own to say
        ("&&", whole("make release"), False),
    ],
)
def test_only_a_clear_difference_is_another_request(detail: str, shown: Classification, another: bool) -> None:
    hook = HookState(AgentState.NEEDS_PERMISSION, datetime.now(UTC), tool_name="Bash", detail=detail)
    assert contradicts(hook, shown) is another


def test_one_call_has_one_id_however_its_input_is_ordered() -> None:
    assert call_id("Edit", {"a": 1, "b": 2}) == call_id("Edit", {"b": 2, "a": 1}) != call_id("Write", {"a": 1, "b": 2})


def test_a_question_that_cannot_be_read_has_an_id_too(s: Waiting) -> None:
    s.asks({"questions": []}, "AskUserQuestion", "PreToolUse")
    assert s.id.startswith("c-")


def test_what_a_linked_server_tells_is_named_by_it_alone() -> None:
    asked = PendingAction(state=AgentState.NEEDS_PERMISSION, tool_name="Bash", detail="make build")
    told = Effective(AgentState.NEEDS_PERMISSION, StateSource.REMOTE, None, asked)
    assert with_id(LiveSession(), told, None) is told
