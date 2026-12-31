"""A headless Codex thread's news say which run of numbers their seqs are of, as reading the thread does."""

import asyncio
import time
from pathlib import Path
from typing import Any

from muxtower.sessions.models import ConversationNews
from muxtower.sources.codex.ports import Message
from muxtower.sources.codex.service import CodexSource
from muxtower.sources.codex.store import FileThreadStore
from muxtower.terminal.images import ImageDrop
from tests.test_codex_source import THREAD, FakeAppServer


class Bus:
    def __init__(self) -> None:
        self.heard: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()

    def publish(self, topic: str, payload: Any) -> None:
        if topic.startswith("conversation:"):
            self.heard.put_nowait((topic, payload))


class Says(FakeAppServer):
    """An app-server that says one more reply once its thread is resumed."""

    def __init__(self) -> None:
        super().__init__()
        item = {"type": "agentMessage", "id": "a1", "text": "done"}
        self.messages = [Message("item/completed", {"threadId": THREAD, "item": item}, None)]

    def next_message(self, timeout: float) -> Message | None:
        if self.messages:
            return self.messages.pop()
        time.sleep(0.01)
        return None


def test_the_news_of_a_thread_carry_its_numbering_another_one_after_a_restart(tmp_path: Path) -> None:
    store = FileThreadStore(tmp_path / "threads.json")
    store.save([THREAD])

    async def run() -> tuple[ConversationNews, str | None]:
        source, bus = CodexSource(Says(), store, ImageDrop(tmp_path / "images")), Bus()
        loop = asyncio.create_task(source.run_loop(bus))  # type: ignore[arg-type]
        topic, news = await asyncio.wait_for(bus.heard.get(), 5)
        loop.cancel()
        assert topic == f"conversation:{THREAD}" and [i.text for i in news.items] == ["done"]
        return news, source.conversation(THREAD, 0, 50).numbering

    numberings = []
    for _ in range(2):  # the daemon, and the daemon started again
        news, read = asyncio.run(run())
        assert news.numbering is not None and news.numbering == read
        numberings.append(news.numbering)
    assert numberings[0] != numberings[1]
