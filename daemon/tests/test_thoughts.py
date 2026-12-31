"""What an agent thought, beside its conversation: every format's reasoning as one short line, only for a client that
asks (`thinking=true`), whole when it is opened, across the link to another machine, and unseen by what reads a
conversation otherwise. Made-up text only."""

import asyncio
import dataclasses
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.agents.codex.rollout import RolloutBuilder
from muxtower.errors import Conflict, NotFound
from muxtower.nodes.api import NodeApi
from muxtower.nodes.protocol import METHOD_SINCE
from muxtower.nodes.session import LinkSession
from muxtower.sessions.models import Conversation, ConversationItem, ConversationNews, ItemStatus
from muxtower.sessions.models import ConversationItemKind as Kind
from muxtower.sessions.monitor import Monitor
from muxtower.sessions.thoughts import KEPT, KEPT_TEXT, PREVIEW, SPARE, WHOLE, Thinking, Thoughts
from muxtower.sessions.transcripts import FIRST_ITEMS, TAILS, Transcripts
from muxtower.sources.codex.items import ThreadItems
from muxtower.sources.opencode.items import OpenCodeItems
from tests.fakes import FakeTmux
from tests.media_fakes import phone
from tests.test_codex import rec
from tests.test_linked_conversation import assistant, part
from tests.test_linking import FakeProcesses
from tests.test_nodes import nodes, report
from tests.test_stream import _token
from tests.test_transcripts import line

THOUGHT = "**Look at the build first**\n\nThe log names one missing file."
PREVIEWED = "Look at the build first"


def thinking(text: str, **extra: Any) -> str:
    content = [{"type": "thinking", "thinking": text, "signature": "c2ln"}]
    return json.dumps({"type": "assistant", "message": {"role": "assistant", "content": content}, **extra}) + "\n"


def shown(items: list[ConversationItem]) -> list[tuple[Kind, str | None]]:
    return [(i.kind, i.text) for i in items]


CLAUDE = line("user", "fix the build") + thinking("") + thinking(THOUGHT) + line("assistant", "Fixed.")


# --- the line an item shows --------------------------------------------------------------------------------------


def test_the_line_is_the_first_or_the_latest_while_it_is_written_and_never_long() -> None:
    thoughts = Thoughts()
    first = thoughts.note(1, None, THOUGHT, key="a", streaming=True)
    assert first and (first.text, first.status) == ("The log names one missing file.", ItemStatus.RUNNING)
    done = thoughts.note(1, None, THOUGHT, key="a")
    assert done and (done.text, done.status, done.thought) == (PREVIEWED, ItemStatus.DONE, first.thought)
    assert thoughts.note(1, None, THOUGHT, key="a") is None  # nothing new
    long = thoughts.note(2, None, "word " * 100)
    assert long and long.text and len(long.text) <= PREVIEW and long.text.endswith("…")
    assert thoughts.note(3, None, " \n** **\n") is None


def test_a_long_thought_is_kept_cut_and_only_the_newest_are_kept() -> None:
    thoughts = Thoughts()
    item = thoughts.note(1, None, "x" * (WHOLE + 1))
    assert item and item.thought
    whole = thoughts.whole(item.thought)
    assert whole and len(whole.text) == WHOLE and whole.cut
    for seq in range(2, 3 * KEPT):
        thoughts.note(seq, None, f"thought {seq}")
        assert len(thoughts._kept) <= KEPT * SPARE
    assert thoughts.whole(item.thought) is None
    news = thoughts.take_news()
    assert KEPT <= len(news) <= KEPT * SPARE and news[-1].seq == 3 * KEPT - 1 and thoughts.take_news() == []


def test_long_thoughts_are_kept_to_a_size_and_reading_many_sorts_them_seldom(monkeypatch: pytest.MonkeyPatch) -> None:
    thoughts = Thoughts()
    for seq in range(1, 60):
        thoughts.note(seq, None, f"{seq} " + "x" * WHOLE)
        assert sum(len(t.text) for t in thoughts._kept.values()) == thoughts._size <= KEPT_TEXT * SPARE
    sorts = []
    monkeypatch.setattr("builtins.sorted", lambda *a, real=sorted, **k: sorts.append(1) or real(*a, **k))
    many = Thoughts()
    for seq in range(20_000):
        many.note(seq, None, f"thought {seq}")
    assert len(sorts) < 250  # once in a hundred thoughts, not at each


def test_a_page_has_the_thoughts_between_its_items() -> None:
    thoughts = Thoughts()
    for seq in (1, 3, 5, 7):
        thoughts.note(seq, None, f"thought {seq}")
    items = {seq: ConversationItem(seq=seq, kind=Kind.REPLY, text="r") for seq in (2, 4, 6)}

    def beside(seqs: tuple[int, ...], after: int = 0, limit: int = 50) -> list[int]:
        return [i.seq for i in thoughts.beside([items[s] for s in seqs], items, after, limit)]

    assert beside((2, 4, 6)) == [1, 3, 5, 7]
    assert beside((4, 6)) == [3, 5, 7]  # the latest two items
    assert beside((2, 4)) == [1, 3]  # more items follow
    assert beside((), after=6) == [7]
    assert beside((2, 4, 6), limit=2) == [5, 7]


# --- each format -------------------------------------------------------------------------------------------------


def test_claude_code_thinking_is_beside_the_items_and_an_empty_one_shows_nothing(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    path.write_text(CLAUDE + thinking("a helper's", isSidechain=True))
    said = Transcripts().conversation("s1", str(path), 0, 50, None)
    assert shown(said.items) == [(Kind.PROMPT, "fix the build"), (Kind.REPLY, "Fixed.")]
    assert shown(said.thoughts) == [(Kind.THINKING, PREVIEWED)]
    order = [i.kind for i in said.with_thoughts().items]
    assert order == [Kind.PROMPT, Kind.THINKING, Kind.REPLY]
    assert "thoughts" not in said.model_dump() and "missing file" not in said.with_thoughts().model_dump_json()


def test_thinking_in_one_message_with_its_reply_comes_before_it(tmp_path: Path) -> None:
    content = [{"type": "thinking", "thinking": THOUGHT}, {"type": "text", "text": "Fixed."}]
    path = tmp_path / "s.jsonl"
    path.write_text(line("user", "go") + json.dumps({"type": "assistant", "message": {"content": content}}) + "\n")
    said = Transcripts().conversation("s1", str(path), 0, 50, None).with_thoughts()
    assert [i.kind for i in said.items] == [Kind.PROMPT, Kind.THINKING, Kind.REPLY]


def test_codex_reasoning_is_told_once_and_encrypted_reasoning_is_not() -> None:
    builder = RolloutBuilder()
    lines = [
        rec("event_msg", type="user_message", message="run the tests"),
        rec("event_msg", type="agent_reasoning", text=THOUGHT),
        rec("response_item", type="reasoning", summary=[{"type": "summary_text", "text": THOUGHT}], content=None),
        rec("response_item", type="reasoning", summary=[], encrypted_content="b3BhcXVl"),
        rec("event_msg", type="agent_message", message="They pass."),
    ]
    items = builder.feed_lines([one.encode() for one in lines])
    assert [i.kind for i in items] == [Kind.PROMPT, Kind.REPLY]
    assert [(i.seq, i.text) for i in builder.thoughts.take_news()] == [(3, PREVIEWED)]


def test_the_app_servers_reasoning_is_kept_beside_its_items() -> None:
    items = ThreadItems()
    assert items.item({"type": "reasoning", "id": "r1", "summary": [], "content": []}, False) is None
    said = items.item({"type": "reasoning", "id": "r1", "summary": [THOUGHT], "content": []}, True)
    assert said and (said.kind, said.text, said.status) == (Kind.THINKING, PREVIEWED, ItemStatus.DONE)
    assert not items.items
    assert said.thought and items.thoughts.whole(said.thought) == Thinking(text=THOUGHT)


def test_opencode_reasoning_streams_its_latest_line_and_reads_again_under_the_same_id() -> None:
    live = OpenCodeItems("ses_a")
    live.message(assistant("m1"))
    live.part(part("p0", "m1", "text", text="Looking."))
    assert live.part(part("p1", "m1", "reasoning", text="", time={"start": 1})) is None
    first = live.delta({"partID": "p1", "field": "text", "delta": "Look at the build\n"})
    more = live.delta({"partID": "p1", "field": "text", "delta": "then the log"})
    assert first and more and (first.text, more.text) == ("Look at the build", "then the log")
    assert more.status is ItemStatus.RUNNING
    text = "Look at the build\nthen the log"
    done = live.part(part("p1", "m1", "reasoning", text=text, time={"start": 1, "end": 2}))
    assert done and (done.text, done.status) == ("Look at the build", ItemStatus.DONE)
    assert [i.kind for i in live.after(0, 50)] == [Kind.REPLY]

    stored = OpenCodeItems("ses_a")  # its store read again: other numbers, the same thought
    stored.load([{"info": assistant("m1"), "parts": [part("p1", "m1", "reasoning", text=text, time={"end": 2})]}])
    assert done.thought and stored.thoughts.whole(done.thought) == Thinking(text=text)


# --- asked for, and opened ---------------------------------------------------------------------------------------


@pytest.fixture
def claude(app: FastAPI, tmux: FakeTmux, tmp_path: Path) -> tuple[TestClient, str, Path]:
    path = tmp_path / "t.jsonl"
    path.write_text(CLAUDE)
    pane = tmux.add_pane("default", "work", "claude")
    pane.info = dataclasses.replace(pane.info, pid=4242)
    Monitor(app.state.sessions, FakeProcesses({}, {4242: str(path)})).tick()
    client = phone(app)
    (session,) = client.get("/v1/sessions").json()
    return client, session["id"], path


def test_only_a_client_that_asks_gets_thoughts_and_opens_one_whole(claude: tuple[TestClient, str, Path]) -> None:
    client, sid, _ = claude
    url = f"/v1/sessions/{sid}"
    plain = client.get(f"{url}/conversation").json()
    assert [i["kind"] for i in plain["items"]] == ["prompt", "reply"] and "thoughts" not in plain
    asked = client.get(f"{url}/conversation", params={"thinking": True})
    assert [i["kind"] for i in asked.json()["items"]] == ["prompt", "thinking", "reply"]
    assert "missing file" not in asked.text  # the line alone
    item = asked.json()["items"][1]
    whole = client.get(f"{url}/items/{item['seq']}/thinking", params={"thought": item["thought"]})
    assert whole.json() == {"text": THOUGHT, "cut": False}
    assert client.get(f"{url}/items/{item['seq']}/thinking", params={"thought": "0" * 16}).status_code == 404
    window = client.get(f"{url}/conversation", params={"thinking": True, "around": 16}).json()["items"]
    assert [i["kind"] for i in window] == ["prompt", "thinking", "reply"]


def test_a_thought_is_read_again_from_a_transcript_no_longer_followed(tmp_path: Path) -> None:
    for name, text, key in (
        ("t.jsonl", CLAUDE, None),
        ("rollout-a.jsonl", rec("event_msg", type="user_message", message="go")
         + rec("response_item", type="reasoning", summary=[{"text": THOUGHT}]), "codex"),
    ):  # fmt: skip
        path = tmp_path / name
        path.write_text(text)
        (item,) = Transcripts().conversation("s1", str(path), 0, 50, key).thoughts
        assert item.thought
        assert Transcripts().thinking("s1", str(path), item.seq, item.thought, key) == Thinking(text=THOUGHT)
        assert Transcripts().thinking("s1", str(path), item.seq, "other", key) is None


def test_a_thought_of_a_transcript_read_from_its_end_is_never_another_ones(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    padding = json.dumps({"type": "queue-operation", "pad": "x" * TAILS[0]}) + "\n"
    rows = "".join(line("assistant", f"reply {n}") for n in range(300))
    path.write_text(thinking("an old one") + padding + thinking(THOUGHT) + rows)
    follower = Transcripts()
    (item,) = follower.conversation("s1", str(path), 0, 400, None).thoughts
    assert item.text == PREVIEWED and item.thought
    assert follower.thinking("s1", str(path), item.seq, item.thought, None) == Thinking(text=THOUGHT)
    # A seq from a daemon that numbered from the part it read, where the old one is: not the old one.
    assert Transcripts().thinking("s1", str(path), 15, item.thought, None) is None


# --- live --------------------------------------------------------------------------------------------------------


def test_the_stream_carries_thoughts_only_where_asked(app: FastAPI, claude: tuple[TestClient, str, Path]) -> None:
    client, sid, _ = claude
    token = _token({"Authorization": client.headers["Authorization"]})
    thought = ConversationItem(seq=90, kind=Kind.THINKING, text="Next", thought="t")
    reply = ConversationItem(seq=96, kind=Kind.REPLY, text="Done")
    for asks in (False, True):
        with client.websocket_connect(f"/v1/stream?access_token={token}") as ws:
            ws.send_json({"type": "subscribe", "topic": "conversation", "session_id": sid, "thinking": asks})
            first = [i["kind"] for i in ws.receive_json()["items"]]
            assert first == (["prompt", "thinking", "reply"] if asks else ["prompt", "reply"])
            for news in ([thought], [reply, thought]):
                ws.portal.call(lambda n=news: app.state.bus.publish(f"conversation:{sid}", ConversationNews(n)))
            got = [i["seq"] for i in ws.receive_json()["items"]]
            assert got == ([90] if asks else [96])  # a frame of thoughts alone is not sent to who did not ask
            if asks:
                assert [i["seq"] for i in ws.receive_json()["items"]] == [90, 96]


def test_a_followed_transcripts_news_say_its_thoughts(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    path.write_text(line("user", "go"))
    transcripts = Transcripts()
    transcripts.conversation("s1", str(path), 0, 50, None)
    with path.open("a") as f:
        f.write(thinking(THOUGHT))
    news = ConversationNews(transcripts.poll({"s1": str(path)})["s1"])
    assert news.items == [] and shown(news.thoughts) == [(Kind.THINKING, PREVIEWED)]
    assert transcripts.poll({"s1": str(path)}) == {}


@pytest.mark.parametrize("thought", [60, 200])
def test_thoughts_take_no_items_place_when_a_session_moves_to_another_transcript(tmp_path: Path, thought: int) -> None:
    path, moved = tmp_path / "t.jsonl", tmp_path / "moved.jsonl"
    path.write_text(line("user", "go"))
    transcripts = Transcripts()
    transcripts.conversation("s1", str(path), 0, 50, None)
    replies = [line("assistant", f"reply {n}") for n in range(250)]
    moved.write_text("".join(r + (thinking(f"thought {n}") if n < thought else "") for n, r in enumerate(replies)))
    news = ConversationNews(transcripts.poll({"s1": str(moved)})["s1"])
    assert [i.text for i in news.items] == [f"reply {n}" for n in range(250 - FIRST_ITEMS, 250)]
    assert len(news.thoughts) == min(thought, FIRST_ITEMS) and news.thoughts[-1].text == f"thought {thought - 1}"


# --- another machine ---------------------------------------------------------------------------------------------

ITEM = ConversationItem(seq=16, kind=Kind.REPLY, text="Done")
ASIDE = ConversationItem(seq=15, kind=Kind.THINKING, text="Next", thought="t")


def test_a_node_tells_thoughts_apart_from_its_items(tmp_path: Path) -> None:
    sent: list[str] = []

    class Socket:
        async def send(self, frame: str) -> None:
            sent.append(frame)

    async def pump() -> None:
        session = LinkSession.__new__(LinkSession)
        session.queue, session.ws = asyncio.Queue(), Socket()  # type: ignore[assignment]
        session.queue.put_nowait(("conversation:a1", ConversationNews([ASIDE, ITEM], "t1", "n1")))
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(session.pump(), 0.05)

    asyncio.run(pump())
    (frame,) = sent
    data = json.loads(frame)["data"]
    assert [i["seq"] for i in data["items"]] == [16] and [i["seq"] for i in data["thoughts"]] == [15]

    hub, source, bus = nodes(tmp_path)
    name, _ = hub.claim("build-box")
    hub.on_event(name, "sessions", [report(id="a1")])
    assert source.views()
    heard: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    bus.subscribe("conversation:*", heard)
    hub.on_event(name, "conversation", data)
    _, news = heard.get_nowait()
    assert (news.items, news.thoughts) == ([ITEM], [ASIDE])
    assert (news.thread, news.numbering) == ("t1", "n1")  # over the whole link, node to hub


def test_a_node_answers_a_hub_that_asks_and_one_that_does_not() -> None:
    api = NodeApi.__new__(NodeApi)
    api.directory = Mock()
    api.directory.conversation.return_value = Conversation(
        session_id="a1", items=[ITEM], latest_seq=16, thoughts=[ASIDE]
    )
    api.directory.thinking.return_value = Thinking(text=THOUGHT)
    ask = {"session_id": "a1", "after": 0, "limit": 50}
    assert [i["seq"] for i in api.handle("conversation", ask)["items"]] == [16]
    assert [i["seq"] for i in api.handle("conversation", {**ask, "thinking": True})["items"]] == [15, 16]
    said = api.handle("thinking", {"session_id": "a1", "seq": 15, "thought": "t"})
    assert said == {"text": THOUGHT, "cut": False}


def test_the_hub_sets_a_nodes_thoughts_apart_and_asks_no_older_node_for_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub, source, _ = nodes(tmp_path)
    name, _ = hub.claim("build-box")
    hub.on_event(name, "sessions", [report(id="a1")])
    (view,) = source.views()
    calls: list[str] = []

    def call(_: str, method: str, params: dict[str, Any] | None = None, **__: Any) -> Any:
        calls.append(method)
        if method == "thinking":
            return {"text": THOUGHT, "cut": False}
        return Conversation(session_id="a1", items=[ASIDE, ITEM], latest_seq=16).model_dump(mode="json")

    monkeypatch.setattr(source, "_call", call)
    link = Mock(protocol_version=METHOD_SINCE["thinking"])
    monkeypatch.setattr(hub, "link_of", lambda _: link)
    said = source.conversation(view.id, 0, 50)
    assert (said.items, said.thoughts) == ([ITEM], [ASIDE])
    assert source.thinking(view.id, 15, "t").text == THOUGHT
    link.protocol_version -= 1
    calls.clear()
    with pytest.raises(Conflict, match="update muxtower there"):
        source.thinking(view.id, 15, "t")
    assert calls == []


# --- who else reads a conversation -------------------------------------------------------------------------------


def test_what_reads_a_conversation_otherwise_sees_no_thought(
    app: FastAPI, claude: tuple[TestClient, str, Path], caplog: pytest.LogCaptureFixture
) -> None:
    """Read aloud, side chats, team tools, archives and the like all read it here, without asking for thoughts."""
    client, sid, path = claude
    directory = app.state.directory
    for said in (directory.conversation(sid, 0, 50), directory.conversation(sid, 0, 50, around=16)):
        assert Kind.THINKING not in {i.kind for i in said.items}
        assert PREVIEWED not in said.model_dump_json()
    with pytest.raises(NotFound):
        directory.thinking(sid, 47, "nope")
    found = client.get("/v1/search", params={"q": "missing file"})
    assert found.status_code != 200 or THOUGHT not in found.text
    assert PREVIEWED not in caplog.text and str(path) and "missing file" not in caplog.text
