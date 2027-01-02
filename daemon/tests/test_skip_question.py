"""The owner skips the question they see and a held message goes in its place: one Escape, only for that very question,
and the message stays held whenever anything is not as it was."""

import asyncio
import json
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from muxtower.errors import Conflict
from muxtower.nodes.api import NodeApi
from muxtower.nodes.hub import NodeLink
from muxtower.nodes.protocol import Hello
from muxtower.runtimes.models import AgentState
from muxtower.runtimes.spec import RuleConfig, load_runtimes
from muxtower.sessions.skipping import JUST_ANSWERED, NOT_FOR_SKIPPING, OTHER_PROMPT, SKIPPED
from muxtower.terminal.models import Sender, SendInput
from muxtower.terminal.ports import PaneRef
from tests import screens
from tests.dismissing import dismiss_on_escape, fast_dismiss
from tests.fakes import FakeTmux

DB = {"question": "Which database should I use?", "options": [{"label": "SQLite"}, {"label": "Postgres"}]}
THEME = {"question": "Which colour theme?", "options": [{"label": "Light"}, {"label": "Dark"}]}
EXTRAS = {"question": "Which extras?", "multiSelect": True, "options": [{"label": "Search"}, {"label": "Export"}]}
ESC = ("key", "Escape")
SENT = [("text", "also do X"), ("key", "Enter")]
RULE = "─" * 100
WORDS_IN_BOX = f"{RULE}\n❯ half a thought\n{RULE}\n  ? for shortcuts\n"
PICTURE = {"media_type": "image/png", "data": "iVBORw0KGgo="}


class Asking:
    """A session muxtower started whose agent asks a question, with "also do X" held meanwhile, over the API."""

    def __init__(
        self, app: FastAPI, tmux: FakeTmux, cwd: Path, asked: list[dict[str, Any]], screen: str = screens.QUESTION
    ) -> None:
        self.app, self.tmux = app, tmux
        fast_dismiss(app)
        _, token = app.state.tokens.create("phone")
        self.client, self.auth = TestClient(app), {"Authorization": f"Bearer {token}"}
        made = self.client.post("/v1/sessions", json={"runtime": "claude", "cwd": str(cwd)}, headers=self.auth)
        self.id: str = made.json()["id"]
        self.url = f"/v1/sessions/{self.id}"
        self.pane = next(iter(tmux.panes.values()))
        self.pane.screen = screens.IDLE_BOX
        app.state.monitor.tick()
        self.hook("PreToolUse", asked)
        self.shows(screen)
        self.hold("also do X")

    def hook(self, event: str, asked: list[dict[str, Any]] | None = None, tool: str = "AskUserQuestion") -> None:
        body = {"hook_event_name": event, "tool_name": tool, "tool_input": {"questions": asked or []}}
        head = {"Authorization": f"Bearer {self.pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": self.id}
        assert self.client.post("/v1/hooks/claude-code", json=body, headers=head).status_code == 200

    def hold(self, text: str, **more: Any) -> None:
        said = self.client.post(f"{self.url}/input", headers=self.auth, json={"text": text, "enter": True, **more})
        assert said.status_code == 202, said.text

    def shows(self, screen: str) -> None:
        self.pane.screen = screen
        self.app.state.monitor.tick()

    def view(self) -> dict[str, Any]:
        found: dict[str, Any] = self.client.get(self.url, headers=self.auth).json()
        return found

    @property
    def asked(self) -> str:
        return str(self.view()["pending"]["request_id"])

    def held(self) -> list[tuple[str, str]]:
        return [(h["text"], h["delivery"]) for h in self.view()["held_inputs"]]

    def skip(self, asked: str, at: int = 0) -> tuple[int, str]:
        held = self.app.state.directory.held_views(self.id)[at].id
        said = self.client.post(
            f"{self.url}/held-inputs/{held}/send", params={"skip_question": asked}, headers=self.auth
        )
        return said.status_code, said.json()["detail"] if said.content else ""

    def deny(self, asked: str) -> int:
        return self.client.post(f"{self.url}/deny", json={"expected": asked}, headers=self.auth).status_code

    def on_escape(self, then: Callable[[], None]) -> None:
        """What happens as the Escape lands."""
        press = self.tmux.send_key

        def send_key(ref: PaneRef, key: str) -> None:
            press(ref, key)
            if key == "Escape":
                then()

        self.tmux.send_key = send_key  # type: ignore[method-assign]


@pytest.fixture
def s(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> Asking:
    return Asking(app, tmux, tmp_path, [DB])


@pytest.mark.parametrize(
    ("asked", "screen"),
    [
        ([DB], screens.QUESTION),
        ([DB], screens.ASK_LIKE_PERMISSION_NARROW),
        ([DB, THEME, EXTRAS], screens.ASK_TABS_WIDE),
        ([DB, THEME, EXTRAS], screens.ASK_TABS_SUBMIT),
    ],
    ids=["one question", "one, as drawn now", "several steps", "several, at the last"],
)
def test_one_escape_then_the_message_once(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, asked: list[dict[str, Any]], screen: str
) -> None:
    """Of several steps too: one Escape leaves all of them, seen on Claude Code 2.1.358, which sends no hook then."""
    s = Asking(app, tmux, tmp_path, asked, screen)
    s.hold("and Y")
    s.hold("and Z")
    assert s.view()["pending"]["can_skip"] is True and s.pane.sent == []
    dismiss_on_escape(tmux, s.pane, screens.IDLE_BOX)
    assert s.skip(s.asked, at=1) == (204, "")
    assert s.pane.sent == [ESC, ("text", "and Y"), ("key", "Enter")]
    after = s.view()
    assert after["pending"] is None and after["needs_attention"] is False  # not ten seconds later
    assert s.held() == [("also do X", "owner"), ("and Z", "owner")]


def test_another_question_than_the_one_seen_is_not_skipped(s: Asking) -> None:
    seen = s.asked
    s.hook("PreToolUse", [THEME])
    assert s.asked != seen
    assert s.skip(seen) == (409, OTHER_PROMPT)
    assert s.pane.sent == [] and s.held() == [("also do X", "owner")]


def test_a_question_no_hook_told_of_is_not_skipped(app: FastAPI, tmux: FakeTmux) -> None:
    """In a pane muxtower did not start: its id is made of what the screen shows, not of the question itself."""
    from tests.test_send_held import Held

    held = Held(app, tmux, "claude", screens.QUESTION)
    pending = held.client.get(held.url, headers=held.auth).json()["pending"]
    assert pending["request_id"] and pending["can_skip"] is None
    key = held.held()[0]["id"]
    for asked in ("", "None", "q-0", pending["request_id"]):
        said = held.client.post(
            f"{held.url}/held-inputs/{key}/send", params={"skip_question": asked}, headers=held.auth
        )
        assert (said.status_code, said.json()["detail"]) == (409, OTHER_PROMPT)
    assert held.pane.sent == [] and len(held.held()) == 1


OTHERS = {
    "a permission": screens.PERMISSION,
    "a plan": screens.PLAN,
    "a folder to trust": screens.TRUST,
    "a server to trust": screens.MCP_TRUST,
    "how to sign in": screens.LOGIN_SELECT,
    "a code to type": screens.LOGIN_CODE,
    "its settings": screens.PANEL_CONFIG,
    "some dialog": screens.MULTISELECT_SUBMIT,
    "nothing": screens.IDLE_BOX,
}


@pytest.mark.parametrize("name", OTHERS)
@pytest.mark.parametrize("seen", [False, True], ids=["no look since", "looked at"])
def test_another_prompt_in_its_place_gets_no_key(s: Asking, name: str, seen: bool) -> None:
    """Its hook still has the question: only the screen says that something else is up."""
    asked = s.asked
    s.pane.screen = OTHERS[name]
    if seen:
        s.app.state.monitor.tick()
        assert (s.view()["pending"] or {}).get("can_skip") is None
    code, why = s.skip(asked)
    assert code == 409 and not why.startswith(SKIPPED)
    assert s.pane.sent == [] and len(s.held()) == 1


def test_a_question_that_comes_up_between_the_screen_and_its_hook_gets_no_key(
    s: Asking, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked, read = s.asked, s.tmux.capture_sized

    def then_another(ref: PaneRef) -> Any:
        shown = read(ref)
        s.hook("PreToolUse", [THEME])
        return shown

    monkeypatch.setattr(s.tmux, "capture_sized", then_another)
    assert s.skip(asked) == (409, OTHER_PROMPT) and s.pane.sent == []
    assert s.held() == [("also do X", "owner")]


AFTER = {
    "a permission": screens.PERMISSION,
    "the next question": screens.QUESTION,
    "no input box": screens.TRANSCRIPT_VIEW,
    "words typed as an answer, now in the box": WORDS_IN_BOX,
}


@pytest.mark.parametrize("name", AFTER)
def test_whatever_shows_after_the_escape_the_message_waits_and_nothing_presses_again(s: Asking, name: str) -> None:
    dismiss_on_escape(s.tmux, s.pane, AFTER[name])
    code, why = s.skip(s.asked)
    assert code == 409 and why.startswith(SKIPPED)
    assert ("already holds text" in why) == (AFTER[name] is WORDS_IN_BOX)
    assert s.pane.sent == [ESC] and s.held() == [("also do X", "owner")]
    for _ in range(3):
        s.shows(screens.IDLE_BOX)
    assert s.pane.sent == [ESC]  # nor does it go by itself later


def test_one_look_at_the_box_is_not_enough(s: Asking, monkeypatch: pytest.MonkeyPatch) -> None:
    """The box shows for a moment between two dialogs."""
    asked, looks = s.asked, iter([screens.QUESTION, screens.IDLE_BOX, *[screens.PERMISSION] * 1000000])

    def capture(_: PaneRef) -> tuple[str, int, None]:
        return next(looks), 100, None

    monkeypatch.setattr(s.tmux, "capture_sized", capture)
    assert s.skip(asked)[1] == SKIPPED and s.pane.sent == [ESC]


def test_its_pane_goes_as_the_question_closes(s: Asking) -> None:
    asked = s.asked
    s.on_escape(lambda: s.tmux.panes.clear())
    code, why = s.skip(asked)
    assert code == 409 and why.startswith(SKIPPED) and s.pane.sent == [ESC]
    assert [view.text for view in s.app.state.directory.held_views(s.id)] == ["also do X"]


def test_a_message_that_could_not_be_typed_whole_is_kept_and_said_without_its_words(
    s: Asking, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("could not type: also do X")

    dismiss_on_escape(s.tmux, s.pane, screens.IDLE_BOX)
    monkeypatch.setattr(s.tmux, "send_text", broken)
    code, why = s.skip(s.asked)
    assert code == 409 and why.startswith(SKIPPED) and "look at the session" in why
    assert "also do X" not in why + caplog.text
    assert s.pane.sent == [ESC] and s.held() == [("also do X", "owner")]


@pytest.mark.parametrize("asked", [[THEME], [DB]], ids=["another", "in the same words"])
def test_a_question_told_while_the_box_is_waited_for_stands(s: Asking, asked: list[dict[str, Any]]) -> None:
    """Asked again in the same words it has the same id: only the time its hook came tells the two apart."""
    dismiss_on_escape(s.tmux, s.pane, screens.IDLE_BOX)
    s.on_escape(lambda: s.hook("PreToolUse", asked))
    code, why = s.skip(s.asked)
    assert code == 409 and why.startswith(SKIPPED)
    assert s.pane.sent == [ESC] and s.held() == [("also do X", "owner")]
    pending = s.view()["pending"]
    assert pending is not None and pending["questions"][0]["question"] == asked[0]["question"]


@pytest.mark.parametrize("what", ["picture", "file"])
def test_a_message_that_could_not_go_whole_leaves_the_question_alone(s: Asking, tmp_path: Path, what: str) -> None:
    if what == "picture":
        s.hold("look", images=[PICTURE])
        for file in (tmp_path / "state" / "held").iterdir():
            file.unlink()
    else:
        s.hold("read it", attachments=["0" * 32])
    code, why = s.skip(s.asked, at=1)
    assert code == 409 and not why.startswith(SKIPPED)
    assert s.pane.sent == [] and [text for text, _ in s.held()] == [
        "also do X",
        "look" if what == "picture" else "read it",
    ]


@pytest.mark.parametrize("which", ["goes by itself", "behind one that does", "a first message", "through a login"])
def test_only_a_message_that_waits_for_the_owner_takes_its_place(s: Asking, which: str) -> None:
    s.hold("and Y")
    directory, asked = s.app.state.directory, s.asked
    first, second = directory._held[s.id].values()
    if which == "goes by itself":
        second.deliver_after = True
    elif which == "behind one that does":
        first.deliver_after = True
    elif which == "a first message":
        second.first = True
    else:
        directory._held_login.add(s.id)
    code, why = s.skip(asked, at=1)
    assert code == 409 and (why == NOT_FOR_SKIPPING or which == "through a login")
    assert s.pane.sent == [] and len(s.held()) == 2


def test_two_taps_press_once_and_send_once(s: Asking) -> None:
    asked, said = s.asked, []
    dismiss_on_escape(s.tmux, s.pane, screens.IDLE_BOX)
    held = s.app.state.directory.held_views(s.id)[0].id

    def tap() -> None:
        url = f"{s.url}/held-inputs/{held}/send"
        said.append(s.client.post(url, params={"skip_question": asked}, headers=s.auth).status_code)

    taps = [threading.Thread(target=tap) for _ in range(2)]
    for thread in taps:
        thread.start()
    for thread in taps:
        thread.join()
    assert sorted(said) == [204, 404] and s.pane.sent == [ESC, *SENT] and s.held() == []


def test_a_second_tap_after_a_question_that_did_not_close_presses_nothing(s: Asking) -> None:
    """It may have waited for the first one's two seconds: the time counts from their end."""
    asked = s.asked
    assert s.skip(asked) == (409, SKIPPED)
    assert s.skip(asked) == (409, JUST_ANSWERED)
    assert s.pane.sent == [ESC] and s.held() == [("also do X", "owner")]


def test_the_tap_and_cancel_together_press_once(s: Asking) -> None:
    asked = s.asked
    dismiss_on_escape(s.tmux, s.pane, screens.IDLE_BOX)
    assert s.skip(asked)[0] == 204
    assert s.deny(asked) == 409  # nothing to say no to any more
    assert s.pane.sent == [ESC, *SENT]


def answered(s: Asking, how: str, asked: str) -> None:
    if how == "cancel":
        assert s.deny(asked) == 200
    elif how == "a choice":
        assert s.client.post(f"{s.url}/approve", json={"option": "1"}, headers=s.auth).status_code == 200
    elif how == "a key":
        said = s.client.post(f"{s.url}/input", json={"key": "Escape"}, headers=s.auth)
        assert said.status_code == 204
    else:  # tmux failed on the way
        press = s.tmux.send_key

        def broken(ref: PaneRef, key: str) -> None:
            press(ref, key)
            raise RuntimeError("tmux gave no answer")

        s.tmux.send_key = broken  # type: ignore[method-assign]
        with pytest.raises(RuntimeError):
            s.app.state.directory.deny(s.id, asked)
        s.tmux.send_key = press  # type: ignore[method-assign]


@pytest.mark.parametrize("how", ["cancel", "a choice", "a key", "cancel, broken off"])
def test_a_question_just_answered_and_still_drawn_gets_no_escape(s: Asking, how: str) -> None:
    asked = s.asked
    answered(s, how, asked)
    pressed = list(s.pane.sent)
    assert pressed and s.skip(asked) == (409, JUST_ANSWERED)
    assert s.pane.sent == pressed and s.held() == [("also do X", "owner")]
    approvals = s.app.state.approvals
    now = approvals.clock
    approvals.clock = lambda: now() + 2.1
    dismiss_on_escape(s.tmux, s.pane, screens.IDLE_BOX)
    assert s.skip(asked)[0] == 204 and s.pane.sent == [*pressed, ESC, *SENT]


@pytest.mark.parametrize("fails", [False, True], ids=["typed", "typed in part"])
def test_words_typed_slowly_into_the_dialog_count_from_their_end(
    s: Asking, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    now, press = [1000.0], s.tmux.send_text
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _: None)
    monkeypatch.setattr("muxtower.terminal.service.time", clock)
    s.app.state.approvals.clock = clock.monotonic

    def slow(ref: PaneRef, text: str) -> None:
        press(ref, text)
        now[0] += 5
        if fails:
            raise RuntimeError("tmux gave no answer")

    monkeypatch.setattr(s.tmux, "send_text", slow)
    s.hold("SQLite")
    asked, directory = s.asked, s.app.state.directory
    second = directory.held_views(s.id)[1].id
    if fails:
        with pytest.raises(Conflict):
            directory.resolve_held(s.id, second, type_now=True)
    else:
        directory.resolve_held(s.id, second, type_now=True)
    pressed = list(s.pane.sent)
    assert ("text", "SQLite") in pressed and s.skip(asked) == (409, JUST_ANSWERED)
    assert s.pane.sent == pressed and ("also do X", "owner") in s.held()


def test_nobody_else_skips_a_question(s: Asking) -> None:
    """The owner's plain text waits, a teammate's task is not taken, an agent's words are typed as an answer."""
    directory = s.app.state.directory
    s.hold("plain text")
    assert directory.send_if_no_dialog(s.id, SendInput(text="a task", enter=True)) is False
    assert s.pane.sent == [] and [text for text, _ in s.held()] == ["also do X", "plain text"]
    directory.send_input(s.id, SendInput(text="SQLite", enter=True), sender=Sender.TEAM, restricted=True)
    assert ESC not in s.pane.sent and len(s.held()) == 2


@pytest.mark.parametrize(
    ("asked", "screen", "can"),
    [
        ([DB], screens.QUESTION, True),
        ([DB, EXTRAS], screens.ASK_TABS_WIDE, True),
        ([DB, EXTRAS], screens.ASK_TABS_MULTI, None),  # the step to tick reads as some dialog
        ([EXTRAS], screens.MULTISELECT_SUBMIT, None),
        ([EXTRAS], screens.QUESTION, None),
        ([DB], screens.IDLE_BOX, None),  # its hook came before it was drawn
    ],
    ids=["one", "of several", "of several, one to tick", "one to tick", "to tick, by its hook alone", "not drawn yet"],
)
def test_the_session_says_which_question_can_be_skipped(
    app: FastAPI, tmux: FakeTmux, tmp_path: Path, asked: list[dict[str, Any]], screen: str, can: bool | None
) -> None:
    s = Asking(app, tmux, tmp_path, asked, screens.QUESTION)
    s.shows(screen)
    assert s.view()["pending"]["can_skip"] is can


@pytest.mark.parametrize("why", ["linked", "shared"])
def test_not_where_its_messages_go_another_way(s: Asking, why: str) -> None:
    asked, live = s.asked, s.app.state.sessions.live_of(s.id)
    if why == "linked":
        live.linked = True
    else:
        live.multiple_threads = True
    assert s.view()["pending"]["can_skip"] is None
    assert s.skip(asked)[0] == 409 and s.pane.sent == []


def test_only_a_named_question_left_by_the_usual_keys_may_say_it() -> None:
    for more in (
        {"state": AgentState.NEEDS_PERMISSION},
        {"deny": [{"key": "q"}]},
        {"kind": "dialog"},
        {"takes_text": True},
        {"login": True},
        {"unnamed": True},
    ):
        with pytest.raises(ValidationError, match="skippable"):
            RuleConfig.model_validate(
                {"name": "q", "state": AgentState.NEEDS_ANSWER, "pattern": "x", "skippable": True, **more}
            )
    said = {(name, r.name) for name, rt in load_runtimes(None).items() for r in rt.config.rules if r.skippable}
    assert said == {("claude-code", "question")}  # each one seen on the real agent


@pytest.mark.parametrize("old", ["", "node", "hub"])
def test_across_the_link(make_app: Callable[..., FastAPI], tmp_path: Path, tmux: FakeTmux, old: str) -> None:
    """`old`: that side is from before the word. An older node never says `can_skip`, and drops the word; an older hub
    never passes it on. Either way no key goes, and the message stays held on its node."""
    node = make_app(state_dir=tmp_path / "node")
    s = Asking(node, tmux, tmp_path, [DB])
    dismiss_on_escape(tmux, s.pane, screens.IDLE_BOX)
    api = NodeApi(node.state.directory, None, None, None, node.state.audit, None)  # type: ignore[arg-type]
    hub = make_app(state_dir=tmp_path / "hub")
    name, _ = hub.state.nodes.claim("build-box")
    told = json.loads(json.dumps(api.sessions()))
    if old:
        for session in told["sessions"] if isinstance(told, dict) else told:
            session["pending"].pop("can_skip")
    hub.state.nodes.on_event(name, "sessions", told)
    _, token = hub.state.tokens.create("phone")
    url, auth = f"/v1/sessions/{name}~{s.id}", {"Authorization": f"Bearer {token}"}
    asked: list[dict[str, Any]] = []

    async def run() -> SimpleNamespace:
        async def send(frame: str) -> None:
            request = json.loads(frame)
            asked.append(request["params"])
            try:
                answer = {"result": await asyncio.to_thread(api.handle, request["method"], request["params"])}
            except Exception as error:  # noqa: BLE001 - as the link says it
                answer = {"error": {"status": 409, "message": str(error)}}
            link.answered({"id": request["id"], **answer})

        async def hangup(_: int) -> None:
            pass

        link = NodeLink(name, send, hangup)
        hub.state.nodes.take(name, link, Hello(protocol=13, oldest=1, name=name, version="1"))

        def tap() -> SimpleNamespace:
            client = TestClient(hub)
            view = client.get(url, headers=auth).json()
            params = {} if old == "hub" else {"skip_question": view["pending"]["request_id"]}
            said = client.post(f"{url}/held-inputs/{view['held_inputs'][0]['id']}/send", params=params, headers=auth)
            return SimpleNamespace(code=said.status_code, can=view["pending"]["can_skip"])

        return await asyncio.to_thread(tap)

    said = asyncio.run(run())
    if old:
        assert (said.code, said.can) == (409, None) and len(asked) == (1 if old == "hub" else 0)
        assert s.pane.sent == [] and s.held() == [("also do X", "owner")]
    else:
        assert (said.code, said.can) == (204, True) and "skip_question" in asked[0]
        assert s.pane.sent == [ESC, *SENT] and s.held() == []
