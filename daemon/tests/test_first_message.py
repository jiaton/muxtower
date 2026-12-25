"""A new session's first message with pictures (`sessions/first_message.py`): held as the session is created, typed in
once its agent is ready, in every runtime that can; never into a dialog or a login, and never lost."""

import base64
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.app import create_app
from muxtower.config import load_settings
from muxtower.errors import Conflict, TooLarge
from muxtower.nodes.hub import Node
from muxtower.nodes.repository import NodeRecord
from muxtower.nodes.source import NodeSource
from muxtower.runtimes.models import RuntimeInfo
from muxtower.runtimes.spec import load_runtimes
from muxtower.sessions.first_message import LATE_SECONDS, FirstMessages
from muxtower.sessions.held import HeldInput, HeldMessage, HeldState
from muxtower.sessions.models import CreateSession
from muxtower.sessions.ports import LoopedSource
from muxtower.sources.codex.service import CodexSource
from muxtower.sources.codex.shared import SharedCodexSource
from muxtower.sources.codex.store import FileThreadStore
from muxtower.terminal.images import ImageDrop
from muxtower.terminal.models import ImageInput, SendInput
from tests import screens
from tests.fakes import FakeTmux
from tests.test_codex_shared import FakeShared
from tests.test_codex_source import FakeAppServer

PICTURE = {"media_type": "image/png", "data": base64.b64encode(b"a made-up picture").decode()}
WORDS = "What does this show?"
RULE = "─" * 40
EMPTY_BOX = {
    "claude-code": f"{RULE}\n❯ \n{RULE}\n  ? for shortcuts",
    "codex": "› \n",
}

BOOTING = [
    "• Booting MCP server: made-up (0s • esc to interrupt)",
    "• Starting MCP servers (0/2): a, b (1s • esc to interrupt)",
]


class Started:
    """A session started with a picture, and its pane."""

    def __init__(self, app: FastAPI, tmux: FakeTmux, runtime: str = "claude-code", **more: object) -> None:
        self.app, self.tmux = app, tmux
        _, token = app.state.tokens.create(f"phone-{uuid4().hex[:6]}")
        self.client, self.auth = TestClient(app), {"Authorization": f"Bearer {token}"}
        body = {"runtime": runtime, "cwd": "/tmp", "prompt": WORDS, "images": [PICTURE], **more}  # noqa: S108
        made = self.client.post("/v1/sessions", json=body, headers=self.auth)
        assert made.status_code == 201, made.text
        self.created: dict[str, Any] = made.json()
        self.id: str = self.created["id"]
        self.pane = tmux.pane(app.state.sessions.record(self.id).pane)

    def shows(self, screen: str, cursor: tuple[int, int] | None = None, ticks: int = 1) -> None:
        self.pane.screen, self.pane.cursor = screen, cursor
        for _ in range(ticks):
            self.app.state.monitor.tick()

    def ready(self, ticks: int = 2) -> None:
        self.shows(screens.IDLE_BOX, ticks=ticks)

    def hears(self, **event: str) -> None:
        """A hook event of its agent."""
        head = {"Authorization": f"Bearer {self.pane.env['MUXTOWER_HOOK_TOKEN']}", "X-Muxtower-Session": self.id}
        assert self.client.post("/v1/hooks/claude-code", json=event, headers=head).is_success

    def view(self) -> dict[str, Any]:
        found: dict[str, Any] = self.client.get(f"/v1/sessions/{self.id}", headers=self.auth).json()
        return found

    def held(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = self.client.get(f"/v1/sessions/{self.id}", headers=self.auth).json()[
            "held_inputs"
        ]
        return found

    def says(self, text: str) -> int:
        sent = self.client.post(f"/v1/sessions/{self.id}/input", headers=self.auth, json={"text": text, "enter": True})
        return sent.status_code

    def texts(self) -> list[str]:
        return [what for kind, what in self.pane.sent if kind == "text"]


@pytest.fixture
def started(app: FastAPI, tmux: FakeTmux) -> Started:
    return Started(app, tmux)


def _arrived_once(s: Started) -> None:
    picture, words, enter = s.pane.sent
    assert picture[0] == "paste" and Path(picture[1]).read_bytes() == b"a made-up picture"
    assert words == ("text", WORDS) and enter == ("key", "Enter")
    assert s.held() == []


def test_it_is_held_before_create_answers_and_goes_in_once_the_box_is_ready_twice(started: Started) -> None:
    assert WORDS not in " ".join(started.pane.argv)  # not on the command line, where its picture could not go
    [held] = started.created["held_inputs"]
    assert (held["kind"], held["delivery"], held["late"]) == ("first", "auto", False)
    started.shows("\n", ticks=3)  # nothing drawn yet: Claude Code and Codex count as idle all the same
    assert started.pane.sent == []
    started.ready(ticks=1)
    assert started.pane.sent == []  # one look is not enough
    started.shows("\n", ticks=1)
    started.ready(ticks=1)
    assert started.pane.sent == []  # nor two with something else between
    started.ready(ticks=1)
    _arrived_once(started)
    started.ready(ticks=3)
    assert len(started.pane.sent) == 3


def test_without_pictures_the_first_message_is_still_a_launch_argument(app: FastAPI, tmux: FakeTmux) -> None:
    s = Started(app, tmux, images=[])
    assert s.pane.argv[-2:] == ["--", WORDS] and s.held() == []


def test_a_trust_dialog_at_its_start_leaves_it_to_go_in_by_itself(started: Started) -> None:
    started.shows(screens.TRUST, ticks=3)
    assert started.pane.sent == []
    assert [h["delivery"] for h in started.held()] == ["auto"]
    started.ready()
    _arrived_once(started)


@pytest.mark.parametrize("runtime", ["claude-code", "codex"])
def test_every_runtime_what_the_owner_sends_next_waits_behind_it(app: FastAPI, tmux: FakeTmux, runtime: str) -> None:
    s = Started(app, tmux, runtime)
    s.shows("")
    assert s.says("and then this") == 202
    assert [h["kind"] for h in s.held()] == ["first", "dialog"]
    assert s.app.state.directory.send_if_no_dialog(s.id, SendInput(text="a teammate's", enter=True)) is False
    s.shows(EMPTY_BOX[runtime], (2, 0) if runtime == "codex" else None, ticks=4)
    assert s.texts() == [WORDS, "and then this"]
    assert s.app.state.directory.send_if_no_dialog(s.id, SendInput(text="a teammate's", enter=True)) is True


def test_a_login_leaves_what_else_is_held_to_the_owner_and_never_the_first_message(started: Started) -> None:
    started.shows(screens.FIRST_LOGIN)
    login = started.client.get(f"/v1/sessions/{started.id}", headers=started.auth).json()["pending"]
    if not (login and login["login"]):
        pytest.fail("the login screen is no longer read as one")
    started.says("perhaps a code")
    started.shows(screens.FIRST_LOGIN, ticks=2)
    assert started.pane.sent == []
    started.ready()
    started.ready(ticks=3)
    assert started.texts() == [WORDS]  # once, and nothing else by itself
    shown = started.client.get(f"/v1/sessions/{started.id}", headers=started.auth).json()
    assert shown["login_input_notice_id"]  # the other's notice, as ever
    assert [(h["text"], h["delivery"]) for h in shown["held_inputs"]] == [("perhaps a code", "owner")]


@pytest.mark.parametrize(("screen", "source"), [(screens.BUSY_BOX, "screen"), (screens.IDLE_BOX, "hook")])
def test_a_session_someone_set_to_work_first_leaves_it_to_the_owner(started: Started, screen: str, source: str) -> None:
    started.ready(ticks=1)
    started.hears(hook_event_name="UserPromptSubmit", prompt="something else")
    started.shows(screen)
    assert started.view()["state"] == "busy" and started.view()["state_source"] == source
    assert [h["delivery"] for h in started.held()] == ["owner"]
    started.hears(hook_event_name="Stop")
    started.ready(ticks=3)
    assert started.pane.sent == []


@pytest.mark.parametrize("boot", BOOTING)
def test_what_codex_does_as_it_starts_is_no_turn(app: FastAPI, tmux: FakeTmux, boot: str) -> None:
    s = Started(app, tmux, "codex")
    s.shows(EMPTY_BOX["codex"], cursor=(2, 0))
    s.shows(f"{boot}\n\n{EMPTY_BOX['codex']}", cursor=(2, 2), ticks=2)
    assert (s.view()["state"], s.view()["state_source"]) == ("busy", "screen")
    assert [h["delivery"] for h in s.held()] == ["auto"] and s.pane.sent == []
    s.shows(EMPTY_BOX["codex"], cursor=(2, 0), ticks=2)
    _arrived_once(s)


def test_with_no_hooks_work_after_its_box_showed_is_taken_for_a_turn(
    started: Started, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = started.app.state.sessions.runtimes["claude-code"]
    monkeypatch.setattr(runtime, "config", runtime.config.model_copy(update={"hooks": None}))
    started.ready(ticks=1)
    started.shows(screens.BUSY_BOX)
    assert [h["delivery"] for h in started.held()] == ["owner"]


def test_working_as_it_starts_is_only_waited_for(started: Started) -> None:
    started.shows(screens.BUSY_BOX, ticks=2)  # by its screen, its box never seen ready
    assert [h["delivery"] for h in started.held()] == ["auto"]
    started.ready()
    _arrived_once(started)


def test_not_ready_for_long_is_only_said(started: Started) -> None:
    now = [0.0]
    started.app.state.directory.firsts = FirstMessages(lambda: now[0])
    started.shows(screens.TRUST)
    now[0] = 10 * LATE_SECONDS  # the owner's time, in a dialog, does not count
    started.shows(screens.TRUST)
    started.shows("\n")
    assert started.held()[0]["late"] is False
    now[0] += LATE_SECONDS
    started.shows("\n")
    assert [(h["late"], h["delivery"]) for h in started.held()] == [(True, "auto")]
    started.ready()
    _arrived_once(started)


def test_send_goes_the_ordinary_way_and_cancel_lets_go(started: Started) -> None:
    [held] = started.held()
    url = f"/v1/sessions/{started.id}/held-inputs/{held['id']}"
    started.shows(screens.TRUST)
    refused = started.client.post(f"{url}/type-now", headers=started.auth)
    assert refused.status_code == 409 and "dialog" in refused.json()["detail"]
    started.shows(f"{RULE}\n❯ half a thought\n{RULE}\n  ? for shortcuts")
    refused = started.client.post(f"{url}/type-now", headers=started.auth)
    assert refused.status_code == 409 and "already holds text" in refused.json()["detail"]
    assert started.pane.sent == [] and [h["id"] for h in started.held()] == [held["id"]]
    started.shows("")
    assert started.client.post(f"{url}/type-now", headers=started.auth).status_code == 204
    _arrived_once(started)


def test_cancel_lets_go_of_it(started: Started) -> None:
    [held] = started.held()
    gone = started.client.delete(f"/v1/sessions/{started.id}/held-inputs/{held['id']}", headers=started.auth)
    assert gone.status_code == 204
    started.ready(ticks=3)
    assert started.held() == [] and started.pane.sent == []


def test_a_restart_of_the_daemon_keeps_it_and_an_older_daemon_would_leave_it_to_the_owner(
    make_app: Callable[..., FastAPI], tmux: FakeTmux
) -> None:
    s = Started(make_app(), tmux)
    db = s.app.state.directory.held_store.db
    with db.connect() as conn:
        [row] = conn.execute("SELECT automatic, kind, by_itself FROM held_inputs").fetchall()
    assert (row["automatic"], row["kind"], row["by_itself"]) == (0, "first_owner", 1)
    s.app = make_app()
    [(_, item)] = s.app.state.directory.held_store.load()[s.id].items
    assert item.first and item.deliver_after
    s.ready()
    assert s.texts() == [WORDS]


def test_the_store_keeps_who_a_first_message_waits_for(app: FastAPI) -> None:
    store = app.state.directory.held_store
    body = HeldMessage(text=WORDS, enter=True, copies=(ImageInput.model_validate(PICTURE),))
    state = HeldState(items=[("a", HeldInput(body, False, first=True)), ("b", HeldInput(body, True))])
    store.save("s1", state)
    assert store.load()["s1"] == state


def test_an_interrupted_session_leaves_it_to_the_owner(started: Started) -> None:
    repo = started.app.state.directory.local.repo
    record = repo.get(started.id)
    record.interrupted_at = datetime.now(UTC)
    repo.upsert(record)
    started.app.state.directory.input_ended(started.id)
    [view] = started.app.state.directory.held_views(started.id)
    assert (view.kind, view.delivery) == ("first", "owner")


def test_an_agent_that_died_with_its_empty_box_on_screen_is_typed_nothing(started: Started) -> None:
    """tmux can take seconds to say how a dead pane's process ended (`reconcile.UNTOLD_SECONDS`): listed until then."""
    pane = started.app.state.sessions.record(started.id).pane
    started.tmux.die_untold(pane)
    started.ready(ticks=4)
    assert len(started.held()) == 1
    url = f"/v1/sessions/{started.id}/held-inputs/{started.held()[0]['id']}/type-now"
    refused = started.client.post(url, headers=started.auth)
    assert refused.status_code == 409 and "ended" in refused.json()["detail"]
    assert started.pane.sent == [] and len(started.held()) == 1


def test_archived_before_it_went_says_one_was_not_sent(started: Started) -> None:
    started.shows(screens.TRUST)
    assert started.client.post(f"/v1/sessions/{started.id}/archive", headers=started.auth).status_code in (200, 204)
    shown = started.client.get(f"/v1/sessions/{started.id}", headers=started.auth).json()
    assert shown["held_not_sent"] == 1


# What is refused, before anything starts


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"prompt": "x" * 20_001, "images": [PICTURE]}, 422),
        ({"images": [PICTURE] * 5}, 422),
        ({"images": [{"media_type": "image/png", "data": "not base64!"}]}, 400),
        ({"runtime": "opencode", "images": [PICTURE]}, 409),
        ({"runtime": "codex", "headless": True, "images": [PICTURE]}, 409),
    ],
)
def test_what_cannot_be_sent_starts_nothing(
    body: dict[str, object], status: int, client: TestClient, auth: dict[str, str], tmux: FakeTmux
) -> None:
    asked = {"runtime": "claude-code", "cwd": "/tmp", **body}  # noqa: S108
    assert client.post("/v1/sessions", json=asked, headers=auth).status_code == status
    assert tmux.panes == {}


def test_a_longer_message_without_pictures_is_taken_as_before(app: FastAPI, tmux: FakeTmux) -> None:
    assert Started(app, tmux, images=[], prompt="x" * 50_000).id


def test_which_runtimes_take_pictures_with_a_first_message() -> None:
    takes = {name: rt.takes_first_images for name, rt in load_runtimes(None).items()}
    assert takes == {"claude-code": True, "codex": True, "antigravity": True, "opencode": False}


def test_what_is_offered_says_each_way_of_running_apart(client: TestClient, auth: dict[str, str]) -> None:
    offered = {r["name"]: r for r in client.get("/v1/runtimes", headers=auth).json()}
    assert offered["codex"]["first_images"] and not offered["codex"]["first_images_headless"]


def _codex_app(tmp_path: Path, tmux: FakeTmux, source: LoopedSource) -> tuple[FastAPI, dict[str, str]]:
    settings = load_settings(
        config_file=tmp_path / "none.toml", env={},
        overrides={"state_dir": tmp_path / "s", "config_dir": tmp_path / "c", "serve_ui": False},
    )  # fmt: skip
    app = create_app(settings, tmux=tmux, run_loops=False, sources=[source])
    return app, {"Authorization": f"Bearer {app.state.tokens.create('phone')[1]}"}


def test_beside_a_shared_app_server_it_is_typed_into_the_pane(tmp_path: Path, tmux: FakeTmux) -> None:
    server = FakeShared()
    app, auth = _codex_app(tmp_path, tmux, SharedCodexSource(server, ImageDrop(tmp_path / "shared")))
    offered = {r["name"]: r for r in TestClient(app).get("/v1/runtimes", headers=auth).json()}["codex"]
    assert (offered["first_images"], offered["first_images_headless"]) == (True, False)  # it starts no thread there
    started = Started(app, tmux, "codex")
    started.shows(EMPTY_BOX["codex"], cursor=(2, 0), ticks=2)
    _arrived_once(started)
    assert not [method for method, _ in server.calls if method.startswith("turn/")]


def test_headless_the_picture_goes_with_the_first_message(tmp_path: Path, tmux: FakeTmux) -> None:
    server = FakeAppServer()
    source = CodexSource(server, FileThreadStore(tmp_path / "threads.json"), ImageDrop(tmp_path / "pictures"))
    app, auth = _codex_app(tmp_path, tmux, source)
    client = TestClient(app)
    offered = {r["name"]: r for r in client.get("/v1/runtimes", headers=auth).json()}["codex"]
    assert offered["headless"] and offered["first_images_headless"]
    asked = {"runtime": "codex", "cwd": str(tmp_path), "headless": True, "prompt": WORDS, "images": [PICTURE]}
    assert client.post("/v1/sessions", json=asked, headers=auth).status_code == 201
    [turn] = [params for method, params in server.calls if method == "turn/start"]
    picture, words = turn["input"]
    assert picture["type"] == "localImage" and Path(picture["path"]).read_bytes() == b"a made-up picture"
    assert words == {"type": "text", "text": WORDS}
    assert tmux.panes == {}


def _to_node(first_images: bool, images: list[ImageInput]) -> dict[str, Any]:
    """What a node that says so of its runtime is asked to create."""
    told = RuntimeInfo(name="made-up", binary="x", available=True, has_hooks=False, first_images=first_images)
    record = NodeRecord("laptop", "a-hash", datetime.now(UTC), runtimes=[told.model_dump(mode="json")])
    node = Node(record)
    source = NodeSource.__new__(NodeSource)
    source.nodes = SimpleNamespace(  # type: ignore[assignment]
        node=lambda _name: node, link_of=lambda _name: SimpleNamespace(launch_prefs=True, accounts=None)
    )
    asked: list[dict[str, Any]] = []

    class Asked(Exception):
        pass

    def call(_link: object, _method: str, params: dict[str, Any], *_: object) -> None:
        asked.append(params["request"])
        raise Asked

    source._call_link = call  # type: ignore[method-assign, assignment]
    with pytest.raises(Asked):
        source.create("laptop", CreateSession(runtime="made-up", images=images))
    return asked[0]


def test_a_node_is_sent_the_field_only_with_pictures() -> None:
    assert "images" not in _to_node(False, [])  # an older one refuses a request with a field it does not know
    assert len(_to_node(True, [ImageInput.model_validate(PICTURE)])["images"]) == 1


def test_a_node_that_takes_none_or_too_much_for_its_link_is_refused_here() -> None:
    with pytest.raises(Conflict):
        _to_node(False, [ImageInput.model_validate(PICTURE)])
    with pytest.raises(TooLarge):
        _to_node(True, [ImageInput(media_type="image/png", data="A" * 6_000_000)] * 3)


# Startup screens as Claude Code 2.1.356 and Codex 0.177.3 drew them (captured with colours; folders made up).
_CLAUDE_FOOT = (
    "  \x1b[38;5;211m⏵⏵ bypass permissions on\x1b[39m \x1b[38;5;248m(shift+tab to cycle) · ← for agents\x1b[39m\n"
)
_CLAUDE_RULE = f"\x1b[38;5;244m{RULE}"
_CODEX_HEAD = (
    "\n  \x1b[38;5;75m>_ \x1b[1m\x1b[39mOpenAI Codex\x1b[0;2m (v0.177.3)\x1b[0m\n     \x1b[2m/tmp/made-up\x1b[0m\n\n"
    "  /review\x1b[2m - review any changes and find issues\x1b[0m\n\n\n"
)
_CODEX_HINT = "\x1b[2mAsk Codex to do anything\x1b[0m"


def _claude_box(line: str) -> str:
    return (
        " \x1b[38;5;174m▐\x1b[48;5;16m▛███▛█\x1b[39m\x1b[49m "
        "  \x1b[1mClaude Code \x1b[0m\x1b[38;5;248mv2.1.356\x1b[39m\n\n\n"
        f"{' ' * 20}\x1b[38;5;248m◐ medium · /effort\x1b[39m\n"
        f"{_CLAUDE_RULE}\n\x1b[39m❯\xa0{line}\n{_CLAUDE_RULE}\n{_CLAUDE_FOOT}"
    )


def _codex_box(line: str, foot: str) -> str:
    rule = f"\x1b[38;5;244m{RULE}"
    return f"{_CODEX_HEAD}{rule}\n\x1b[1m\x1b[39m›\x1b[0m {line}\n{rule}\n\x1b[39m  {foot}\n"


@pytest.mark.parametrize(
    ("runtime", "screen", "ready"),
    [
        ("claude-code", "", False),
        (
            "claude-code",
            f"\n\x1b[38;5;220m{RULE}\n\x1b[39m \x1b[1m\x1b[38;5;220mTrust this folder?\x1b[0m\n\n"
            " \x1b[1m/tmp/made-up\x1b[0m\n\n"
            " \x1b[38;5;153m❯ No, exit\x1b[39m\n   Yes, I trust this folder\n\n"
            " \x1b[38;5;248menter to confirm · esc to cancel\x1b[39m\n",
            False,
        ),
        ("claude-code", _claude_box('\x1b[2mTry "how do I log an error?"\x1b[0m'), True),
        ("claude-code", _claude_box("[Image #1]"), False),
        ("codex", "", False),
        ("codex", _codex_box(_CODEX_HINT, "\x1b[1m?\x1b[0m for shortcuts"), True),
        (
            "codex",
            _codex_box(_CODEX_HINT, "\x1b[1m←\x1b[0m for agents · \x1b[1m?\x1b[0m for shortcuts  ⚠ 1 warning"),
            True,
        ),
        ("codex", _codex_box("\x1b[38;5;6m[Image #1]\x1b[39m", "\x1b[1mtab\x1b[0m to queue message"), False),
    ],
)
def test_the_screens_they_start_with_say_whether_the_box_is_ready(runtime: str, screen: str, ready: bool) -> None:
    assert load_runtimes(None)[runtime].composer_empty(screen) is ready
