"""Live listening: a listened session's turn, when it ends, said in a few spoken words by one stateless
summarizer call with bounded, rolling context; nothing for sessions nobody listens to, nothing said twice,
at most so many a day; the target goes with the phone's connection."""

import asyncio
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.config import DEFAULT_LISTEN_PROMPT
from muxtower.infra.bus import EventBus
from muxtower.listen.service import ListenService, Spoken, SpokenFrame, instructions
from muxtower.runtimes.models import AgentState
from muxtower.sessions.models import ConversationItem, ConversationItemKind, StateSource


class Summarizer:
    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []

    def summarize(self, instructions: str, text: str) -> str:
        self.asked.append((instructions, text))
        return f"说法 {len(self.asked)}"


class Directory:
    def __init__(self) -> None:
        self.session = SimpleNamespace(
            id="s1", name="web-app", team_role="worker", project="acme/web", state=AgentState.BUSY,
            state_source=StateSource.HOOK, last_message="old reply", needs_attention=False, pending=None,
        )  # fmt: skip
        self.items: list[ConversationItem] = []

    def find(self, sid: str) -> Any:
        return self.session if sid == "s1" else None

    def conversation(self, sid: str, after: int, limit: int) -> Any:
        return SimpleNamespace(items=self.items)

    def turn(self, prompt: str, reply: str) -> None:
        at = datetime.now(UTC)
        n = len(self.items) + 1
        self.items += [
            ConversationItem(seq=n * 10, at=at, kind=ConversationItemKind.PROMPT, text=prompt),
            ConversationItem(seq=n * 10 + 1, at=at, kind=ConversationItemKind.REPLY, text=reply),
        ]
        self.session.last_message = reply
        self.session.state = AgentState.IDLE


def _service(d: Directory, s: Summarizer | None, rounds: int = 3, cap: int = 100) -> ListenService:
    return ListenService(d, lambda: s, lambda: rounds, lambda: cap)


def test_a_listened_turn_is_said_once_from_its_context_and_what_came_before_is_not_read_again() -> None:
    d, s = Directory(), Summarizer()
    listen = _service(d, s, rounds=2)
    assert listen.due(0) == []  # nobody listens
    listen.listen("s1")
    d.session.state = AgentState.IDLE
    assert listen.due(10) == []  # the reply there when listening began is not news
    for i in range(4):
        d.session.state = AgentState.BUSY
        listen.due(20 + i * 10)
        d.turn(f"prompt {i}", f"reply {i}")
        assert listen.due(21 + i * 10) == []  # just idle: settling
        assert listen.due(22 + i * 10) == ["s1"]  # a hook said so: half a second will do
        frame = listen.speak("s1")
        assert frame is not None and frame.text == f"说法 {i + 1}" and frame.reply == f"reply {i}"
        assert listen.due(23 + i * 10) == []  # said once
    instructions, text = s.asked[-1]
    assert instructions == DEFAULT_LISTEN_PROMPT.replace(
        "{language}", "the language the assistant's reply is written in"
    )
    assert "Session: web-app · role worker · project acme/web" in text
    assert "User: prompt 3" in text and "Assistant's reply: reply 3" in text
    assert "User: prompt 2" in text and "Said: 说法 3" in text and "User: prompt 1" in text
    assert "prompt 0" not in text  # two earlier rounds, as set
    assert "reply 2" not in text  # earlier replies stand in by what was said of them


def test_a_reply_read_off_a_screen_settles_longer_and_one_waiting_on_the_owner_at_once() -> None:
    d = Directory()
    listen = _service(d, Summarizer())
    listen.listen("s1")
    d.session.state_source = StateSource.SCREEN
    d.turn("go", "done")
    assert listen.due(0) == [] and listen.due(2) == [] and listen.due(4.5) == ["s1"]
    d.turn("again", "which one?")
    d.session.needs_attention = True
    d.session.pending = SimpleNamespace(
        tool_name="Bash", detail="rm -rf build", options=[SimpleNamespace(label="Yes")], more_choices=None
    )
    assert listen.due(10) == ["s1"]
    said = (listen.context("s1") or ("",))[0]
    assert "Waiting for: Bash rm -rf build Options: Yes" in said and "more on its screen" not in said
    d.session.pending.more_choices = True
    assert "Options: Yes (more on its screen)" in (listen.context("s1") or ("",))[0]


def test_a_daily_cap_and_no_summarizer_are_said_once() -> None:
    d, s = Directory(), Summarizer()
    listen = _service(d, s, cap=1)
    listen.listen("s1")
    d.turn("a", "b")
    assert (listen.speak("s1") or SimpleNamespace(text=None)).text == "说法 1"
    capped = listen.speak("s1")
    assert capped is not None and capped.error == "limit" and capped.reply == "b"
    assert listen.speak("s1") is None  # said once a day
    assert len(s.asked) == 1
    none = _service(d, None).speak("s1")
    assert none is not None and none.error == "unavailable"


def test_the_phone_listens_by_subscribing_and_stops_when_it_goes(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    _, token = app.state.tokens.create("phone")
    client = TestClient(app)
    with client.websocket_connect("/v1/stream", subprotocols=["muxtower", f"bearer.{token}"]) as ws:
        ws.send_json({"type": "subscribe", "topic": "spoken", "session_id": "abc"})
        ws.send_json({"type": "ping"})
        ws.receive_json()
        assert app.state.listen.listening() == ["abc"]
        ws.send_json({"type": "subscribe", "topic": "spoken", "session_id": "abc"})  # twice: one listener
        ws.send_json({"type": "ping"})
        ws.receive_json()
        assert app.state.listen._listened["abc"].phones == 1
    assert app.state.listen.listening() == []  # its connection gone: no one listens


def test_play_always_has_the_latest_reply_s_summary_kept_or_made_now() -> None:
    d, s = Directory(), Summarizer()
    listen = _service(d, s, cap=10)
    d.turn("first", "reply one")
    first = listen.latest("s1")  # nobody listened when it ended: made now, on asking
    assert first is not None and getattr(first, "text", None) == "说法 1"
    assert listen.latest("s1") is first and len(s.asked) == 1  # kept: not made twice
    listen.listen("s1")
    d.turn("second", "reply two")
    listen.due(100)
    assert listen.due(101) == ["s1"]
    listen.speak("s1")  # said while it was listened to (the phone maybe away): kept
    assert [k.text for k in listen.kept("s1")] == ["说法 1", "说法 2"]
    assert listen.latest("s1") is listen.kept("s1")[-1] and len(s.asked) == 2
    for i in range(6):
        d.turn(f"p{i}", f"r{i}")
        listen.latest("s1")
    assert len(listen.kept("s1", 5)) == 5  # the last five


def test_play_s_routes(make_app: Callable[..., FastAPI]) -> None:
    app = make_app()
    _, token = app.state.tokens.create("phone")
    auth = {"Authorization": f"Bearer {token}"}
    client = TestClient(app)
    assert client.get("/v1/sessions/nope/spoken", headers=auth).json() == []
    assert client.post("/v1/sessions/nope/spoken", headers=auth).status_code == 404


def test_a_summary_is_voiced_as_soon_as_it_is_made_when_the_hub_has_a_voice() -> None:
    d, s = Directory(), Summarizer()
    listen = _service(d, s)
    voiced: list[str] = []
    listen.tts = SimpleNamespace(why_not=lambda: None, speak=lambda text, language=None: voiced.append(text) or b"mp3")
    d.turn("go", "done")
    listen.speak("s1")
    assert voiced == ["说法 1"]  # ready in the cache before the phone asks
    listen.tts = SimpleNamespace(why_not=lambda: "off", speak=lambda text: voiced.append(text))
    d.turn("again", "done again")
    listen.speak("s1")
    assert voiced == ["说法 1"]  # off: nothing made


def test_it_speaks_the_language_set_or_each_reply_s_own_and_takes_another_prompt() -> None:
    from muxtower.listen.language import detect

    replies = ("修好了测试", "テストを直しました", "테스트를 고쳤어요", "Fixed the test", "PR 212 的 CI 挂了")
    assert [detect(t) for t in replies] == ["zh", "ja", "ko", "en", "zh"]
    d, s = Directory(), Summarizer()
    auto = _service(d, s)
    d.turn("fix it", "I fixed the flaky test and pushed it.")
    frame = auto.speak("s1")
    assert frame is not None and frame.language == "en"
    assert "the language the assistant's reply is written in" in s.asked[-1][0]  # auto: the reply's own
    d.turn("修一下", "测试修好了，已经推上去了。")
    assert (auto.speak("s1") or frame).language == "zh"
    fixed = ListenService(d, lambda: s, lambda: 3, lambda: 100, lambda: "zh", lambda: "Say it in {language}, briefly.")
    d.turn("fix it", "Done, all green.")
    assert (fixed.speak("s1") or frame).language == "zh"  # set: whatever the reply is in
    assert s.asked[-1][0] == "Say it in Chinese (Mandarin, simplified), briefly."  # the prompt set, its placeholder
    assert instructions(DEFAULT_LISTEN_PROMPT, "ja").startswith("Summarise the assistant's last turn")
    assert "主人" not in DEFAULT_LISTEN_PROMPT and "driv" not in DEFAULT_LISTEN_PROMPT


class Held(Summarizer):
    """A summarizer whose call waits until let go: a Play that gave up leaves it running."""

    def __init__(self, fails: Exception | None = None) -> None:
        super().__init__()
        self.started = threading.Event()
        self.go = threading.Event()
        self.fails = fails

    def summarize(self, instructions: str, text: str) -> str:
        self.started.set()
        assert self.go.wait(10)
        if self.fails is not None:
            self.asked.append((instructions, text))
            raise self.fails
        return super().summarize(instructions, text)


class Joined(dict[Any, Any]):
    """`ListenService._making`, telling when a Play found one being made and waits for it."""

    def __init__(self) -> None:
        super().__init__()
        self.joined = threading.Event()

    def get(self, key: Any, default: Any = None) -> Any:
        found = super().get(key, default)
        if found is not None:
            self.joined.set()
        return found


def _watcher(listen: ListenService) -> SpokenFrame | None:
    """What the turn watcher tells of s1, its turn just found to have ended."""
    return listen.ended("s1", datetime.now(UTC))


def _press(listen: ListenService) -> Spoken | SpokenFrame | None:
    return listen.latest("s1")


def _together(
    listen: ListenService, s: Held, then: Callable[[], None] = lambda: None, joins: bool = True,
    asks: tuple[Callable[[ListenService], Any], Callable[[ListenService], Any]] = (_press, _press),
) -> list[Any]:  # fmt: skip
    """Two ask for s1's summary (Plays, unless `asks` says): the second while the first's summarizer call runs."""
    making = listen._making = Joined()
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(asks[0], listen)
        assert s.started.wait(10)
        then()
        second = pool.submit(asks[1], listen)
        assert making.joined.wait(1) is joins
        s.go.set()
        return [f.exception(10) or f.result(10) for f in (first, second)]


def test_a_second_play_waits_for_the_summary_being_made_and_one_call_is_counted() -> None:
    d, s = Directory(), Held()
    listen = _service(d, s, cap=10)
    d.turn("first", "reply one")
    first, second = _together(listen, s)
    assert getattr(first, "text", None) == "说法 1" and second is first
    assert len(s.asked) == 1 and listen._day[1] == 1
    assert listen._making == {}


def test_a_failed_summary_reaches_every_play_waiting_for_it() -> None:
    d, s = Directory(), Held(fails=RuntimeError("cut at 90 s"))
    listen = _service(d, s, cap=10)
    d.turn("first", "reply one")
    first, second = _together(listen, s)
    assert [getattr(f, "error", None) for f in (first, second)] == ["failed", "failed"]
    assert len(s.asked) == 1 and listen._making == {}


def test_what_goes_wrong_making_it_reaches_every_play_waiting_for_it() -> None:
    d, s = Directory(), Held()
    listen = _service(d, s, cap=10)
    d.turn("first", "reply one")

    def broken(_: str, pressed: bool = False) -> Any:
        s.started.set()
        assert s.go.wait(10)
        raise OSError("disk full")

    listen.speak = broken
    first, second = _together(listen, s)
    assert isinstance(first, OSError) and second is first
    assert listen._making == {}


def test_a_play_of_a_newer_reply_makes_its_own() -> None:
    d, s = Directory(), Held()
    listen = _service(d, s, cap=10)
    d.turn("first", "reply one")
    first, second = _together(listen, s, then=lambda: d.turn("second", "reply two"), joins=False)
    assert len(s.asked) == 2 and getattr(first, "text", None) != getattr(second, "text", None)
    # Each kept under the reply it was made of, whichever ended first: a Play of the newer is told the newer.
    assert len({k.reply_hash for k in listen.kept("s1")}) == 2
    assert listen.latest("s1") is second and len(s.asked) == 2


def test_a_reply_that_comes_while_the_conversation_is_read_is_not_taken_for_the_one_summarized() -> None:
    d, s = Directory(), Summarizer()
    listen = _service(d, s, cap=10)
    d.turn("first", "reply one")
    read = d.conversation

    def conversation(sid: str, after: int, limit: int) -> Any:
        found = read(sid, after, limit)
        if d.session.last_message == "reply one":
            d.turn("second", "reply two")  # comes while it is read
        return found

    d.conversation = conversation  # type: ignore[method-assign]
    first = listen.latest("s1")
    assert getattr(first, "text", None) == "说法 1"
    d.conversation = read  # type: ignore[method-assign]
    # Kept under the reply it was made of: Play of the newer one makes its own, never told the older.
    second = listen.latest("s1")
    assert getattr(second, "text", None) == "说法 2" and len(s.asked) == 2


def test_play_past_today_s_cap_is_told_so_every_time() -> None:
    d, s = Directory(), Summarizer()
    listen = _service(d, s, cap=0)
    for n in range(3):
        d.turn(f"p{n}", f"r{n}")
        assert getattr(listen.latest("s1"), "error", None) == "limit"  # never "no reply" (404) after the first
    assert s.asked == []
    listen.listen("s1")
    d.turn("p9", "r9")
    assert listen.speak("s1") is None  # the watcher stays quiet once it was told today


BOTH_ORDERS = pytest.mark.parametrize(
    "asks", [(_watcher, _press), (_press, _watcher)], ids=["watcher first", "press first"]
)


@BOTH_ORDERS
def test_the_watcher_and_a_press_on_one_reply_make_one_call_and_both_get_it(asks: Any) -> None:
    d, s = Directory(), Held()
    listen = _service(d, s, cap=10)
    d.turn("first", "reply one")
    told = _together(listen, s, asks=asks)
    assert [(t.text, t.reply, t.language) for t in told] == [("说法 1", "reply one", "en")] * 2
    assert {type(t) for t in told} == {Spoken, SpokenFrame}  # each in its own form: kept for Play, a frame to stream
    assert len(s.asked) == 1 and listen._day[1] == 1 and len(listen.kept("s1")) == 1
    assert listen._making == {}


@BOTH_ORDERS
def test_the_watcher_and_a_press_on_different_replies_make_their_own(asks: Any) -> None:
    d, s = Directory(), Held()
    listen = _service(d, s, cap=10)
    d.turn("first", "reply one")
    told = _together(listen, s, then=lambda: d.turn("second", "reply two"), joins=False, asks=asks)
    assert [t.reply for t in told] == ["reply one", "reply two"]
    assert len(s.asked) == 2 and listen._day[1] == 2


@BOTH_ORDERS
def test_a_failure_the_watcher_and_a_press_share_does_not_reach_the_next(asks: Any) -> None:
    d, s = Directory(), Held(fails=RuntimeError("cut at 90 s"))
    listen = _service(d, s, cap=10)
    d.turn("first", "reply one")
    assert [t.error for t in _together(listen, s, asks=asks)] == ["failed", "failed"]
    assert len(s.asked) == 1 and listen._making == {}
    s.fails = None
    assert getattr(_press(listen), "text", None) == "说法 2"  # the same reply, asked again: made now
    d.turn("second", "reply two")
    assert getattr(_watcher(listen), "text", None) == "说法 3"


def test_past_the_cap_a_press_that_waited_for_the_quiet_watcher_is_still_told_the_limit() -> None:
    d, s = Directory(), Held()
    listen = _service(d, s, cap=0)
    d.turn("first", "reply one")
    assert getattr(_watcher(listen), "error", None) == "limit"  # told once today
    d.turn("second", "reply two")
    read = d.conversation

    def slow(sid: str, after: int, limit: int) -> Any:
        s.started.set()
        assert s.go.wait(10)
        return read(sid, after, limit)

    d.conversation = slow  # type: ignore[method-assign]
    watcher, press = _together(listen, s, asks=(_watcher, _press))
    assert watcher is None and getattr(press, "error", None) == "limit"
    assert s.asked == []


@pytest.mark.parametrize("ends", ["made", "failed", "broken"])
def test_a_summary_has_left_the_map_when_those_waiting_hear_of_it(monkeypatch: pytest.MonkeyPatch, ends: str) -> None:
    """Else one that asks again on hearing it (a press after the quiet watcher) could find the finished one."""
    d, s = Directory(), Held(fails=RuntimeError("cut at 90 s") if ends == "failed" else None)
    s.go.set()
    listen = _service(d, s, cap=10)
    d.turn("first", "reply one")
    in_flight: list[int] = []  # how many the map held as each was told

    class Told(Future[Any]):
        def set_result(self, result: Any) -> None:
            in_flight.append(len(listen._making))
            super().set_result(result)

        def set_exception(self, exception: BaseException | None) -> None:
            in_flight.append(len(listen._making))
            super().set_exception(exception)

    monkeypatch.setattr("muxtower.listen.service.Future", Told)
    if ends == "broken":

        def broken(_sid: str, pressed: bool = False) -> Any:
            raise OSError("disk full")

        monkeypatch.setattr(listen, "speak", broken)
        with pytest.raises(OSError, match="disk full"):
            _press(listen)
    else:
        assert getattr(_press(listen), "error", None) == (None if ends == "made" else "failed")
    assert in_flight == [0]


def test_the_watcher_tells_a_summary_made_since_the_turn_ended_not_one_of_an_earlier_turn_that_read_the_same() -> None:
    d, s = Directory(), Summarizer()
    listen = _service(d, s, cap=10)
    d.turn("first", "Done.")
    ended = datetime.now(UTC)
    pressed = _press(listen)  # between the turn being found to have ended and the watcher coming to it
    told = listen.ended("s1", ended)
    assert told is not None and told.text == getattr(pressed, "text", None) == "说法 1" and len(s.asked) == 1
    d.turn("second", "Done.")  # another turn, the same words
    told = listen.ended("s1", listen.kept("s1")[-1].at + timedelta(microseconds=1))
    assert told is not None and told.text == "说法 2" and "User: second" in s.asked[-1][1]


def test_a_newer_reply_said_in_place_of_one_that_waited_is_not_said_again() -> None:
    d, s = Directory(), Summarizer()
    listen = _service(d, s, cap=10)
    listen.listen("s1")
    d.turn("first", "reply one")
    listen.due(0)
    assert listen.due(1) == ["s1"]
    d.turn("second", "reply two")  # while the watcher was busy with another session
    told = _watcher(listen)
    assert told is not None and told.reply == "reply two"
    assert listen.due(2) == [] and listen.due(10) == [] and len(s.asked) == 1


async def test_the_turn_watcher_s_loop_joins_the_press() -> None:
    d, s = Directory(), Held()
    listen, bus = _service(d, s, cap=10), EventBus()
    joined = listen._making = Joined()
    listen.listen("s1")
    d.turn("first", "reply one")
    d.session.needs_attention = True  # told at once, without the settling time
    phone: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    bus.subscribe("spoken:s1", phone)
    loop = asyncio.create_task(listen.run_loop(bus))
    try:
        assert await asyncio.to_thread(s.started.wait, 10)  # the watcher's call runs
        press = asyncio.create_task(asyncio.to_thread(_press, listen))
        assert await asyncio.to_thread(joined.joined.wait, 10)
        s.go.set()
        _, frame = await asyncio.wait_for(phone.get(), 10)
        assert frame.text == getattr(await press, "text", None) == "说法 1"
        assert len(s.asked) == 1
    finally:
        s.go.set()
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)
