"""A long transcript is read from its end, and its items are numbered by their true line all the same: a restart, which
reads another part, gives each item the number it had."""

import json
import os
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import BinaryIO

import pytest

from muxtower.agents.agy_files import default_home
from muxtower.claude_conversation import SLOTS
from muxtower.search.text import claude_rows
from muxtower.sessions import line_counts
from muxtower.sessions import transcripts as transcripts_module
from muxtower.sessions.models import Conversation
from muxtower.sessions.thoughts import Thinking
from muxtower.sessions.transcripts import FIRST_ITEMS, TAILS, Transcripts
from tests.media_fakes import PNG, image_block
from tests.test_agy_data import CID
from tests.test_agy_data import line as agy_line
from tests.test_codex import rec
from tests.test_transcripts import line

PAD = " " + "x" * 20_000  # a row of 20 KB: the first tail holds about 200 of them


def claude(n: int) -> str:
    return line("assistant", f"reply {n}{PAD}", timestamp="2026-01-05T12:00:00Z")


def codex(n: int) -> str:
    return rec("event_msg", type="agent_message", message=f"reply {n}{PAD}")


def agy(n: int) -> str:
    return agy_line("PLANNER_RESPONSE", source="MODEL", content=f"reply {n}{PAD}")


FORMATS = [("claude-jsonl", claude, SLOTS), ("codex-rollout", codex, 1), ("agy-jsonl", agy, SLOTS)]


def add(path: Path, row: Callable[[int], str], first: int, last: int) -> None:
    with path.open("a") as f:
        f.write("".join(row(n) for n in range(first, last)))


def numbers(read: Conversation) -> dict[int, int]:
    """Which reply (the line it is on, from 1) has which seq."""
    return {int((i.text or "").split()[1]): i.seq for i in read.items}


@pytest.mark.parametrize(("key", "row", "slots"), FORMATS, ids=[f[0] for f in FORMATS])
def test_a_restart_numbers_a_long_transcript_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, key: str, row: Callable[[int], str], slots: int
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    # Where Antigravity keeps one (read nowhere else); the others are read wherever they are.
    path = default_home() / "brain" / CID / ".system_generated/logs/transcript.jsonl"
    path.parent.mkdir(parents=True)
    add(path, row, 1, 251)
    assert path.stat().st_size > TAILS[0]
    before = Transcripts().conversation("s", str(path), 0, 400, key)
    add(path, row, 251, 351)
    after = Transcripts().conversation("s", str(path), 0, 400, key)  # the daemon started again
    was, now = numbers(before), numbers(after)
    both = was.keys() & now.keys()
    assert len(was) >= FIRST_ITEMS and len(both) > 50 and max(now) == 350
    assert {n: was[n] for n in both} == {n: now[n] for n in both}
    assert now == {n: n * slots for n in now}  # its line in the whole file
    assert before.numbering == after.numbering
    # What an open page asks for: what is newer than the newest it has.
    newer = Transcripts().conversation("s", str(path), before.latest_seq, 400, key)
    assert list(numbers(newer)) == list(range(251, 351))


def test_a_first_read_that_goes_further_back_counts_the_lines_before_it_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Few items in the first tails: read again from further back, numbered by the same lines."""
    monkeypatch.setattr(transcripts_module, "TAILS", (100_000, 400_000, 1_600_000))
    path = tmp_path / "t.jsonl"
    add(path, claude, 1, 301)  # 6 MB, of which the last 1.6 MB hold fewer than FIRST_ITEMS
    monkeypatch.setattr(transcripts_module, "FIRST_ITEMS", 60)
    pieces: list[int] = []
    whole = line_counts._line_ends

    def counted(f: BinaryIO, start: int, end: int) -> int:
        pieces.append(end - start)
        return whole(f, start, end)

    monkeypatch.setattr(line_counts, "_line_ends", counted)
    transcripts = Transcripts()
    read = transcripts.conversation("s", str(path), 0, 400, "claude-jsonl")
    assert len(read.items) >= 60 and numbers(read) == {n: n * SLOTS for n in numbers(read)}
    size = path.stat().st_size
    assert sum(pieces) < size + 1_600_000  # once through, and back over the tails
    # Asked for again when it is no longer followed (an archived session's): not counted through again.
    transcripts.poll({})
    pieces.clear()
    assert transcripts.conversation("s", str(path), 0, 400, "claude-jsonl").items == read.items
    assert sum(pieces) < 4 * 1_600_000


def test_other_transcripts_are_read_while_a_long_one_is_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    long, short = tmp_path / "long.jsonl", tmp_path / "short.jsonl"
    add(long, claude, 1, 251)
    add(short, claude, 1, 3)
    counting, go_on = threading.Event(), threading.Event()
    whole = line_counts._line_ends

    def slow(f: BinaryIO, start: int, end: int) -> int:
        if start == 0:
            counting.set()
            assert go_on.wait(10)
        return whole(f, start, end)

    monkeypatch.setattr(line_counts, "_line_ends", slow)
    transcripts = Transcripts()
    transcripts.conversation("b", str(short), 0, 10, "claude-jsonl")
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(transcripts.conversation, "a", str(long), 0, 400, "claude-jsonl")
        try:
            assert counting.wait(10)
            add(short, claude, 3, 4)
            news = pool.submit(transcripts.poll, {"a": str(long), "b": str(short)}).result(10)
            assert [i.seq for i in news["b"]] == [3 * SLOTS]
        finally:
            go_on.set()
        assert first.result(10).latest_seq == 250 * SLOTS


def test_a_session_that_moves_to_a_long_transcript_has_its_true_lines(tmp_path: Path) -> None:
    short, long = tmp_path / "short.jsonl", tmp_path / "long.jsonl"
    add(short, claude, 1, 3)
    add(long, claude, 1, 301)
    transcripts = Transcripts()
    transcripts.conversation("s", str(short), 0, 10, "claude-jsonl")
    news = transcripts.poll({"s": str(long)})["s"]  # resumed
    assert news[-1].seq == 300 * SLOTS


def test_a_transcript_rewritten_or_replaced_is_counted_anew(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    add(path, claude, 1, 351)
    transcripts = Transcripts()
    transcripts.conversation("s", str(path), 0, 400, "claude-jsonl")
    path.write_text("".join(claude(n) for n in range(1, 251)))  # shorter, in place
    news = transcripts.poll({"s": str(path)})["s"]
    assert news[-1].seq == 250 * SLOTS
    other = tmp_path / "other.jsonl"
    other.write_text("{}\n" * 1000 + "".join(claude(n) for n in range(1, 401)))
    transcripts.poll({})
    os.replace(other, path)
    read = transcripts.conversation("s", str(path), 0, 400, "claude-jsonl")
    assert read.latest_seq == 1400 * SLOTS


def test_a_line_cut_at_the_end_keeps_the_count(tmp_path: Path) -> None:
    """A last line longer than the first tail, still being written: the lines after it have their numbers."""
    path = tmp_path / "t.jsonl"
    add(path, claude, 1, 200)
    half = claude(200).rstrip("\n")
    with path.open("a") as f:
        f.write(half[:-2] + "y" * (TAILS[0] + 1000))
    transcripts = Transcripts()
    transcripts.conversation("s", str(path), 0, 400, "claude-jsonl")
    with path.open("a") as f:
        f.write(half[-2:] + "\n" + claude(201))
    transcripts.poll({"s": str(path)})
    assert transcripts.conversation("s", str(path), 0, 400, "claude-jsonl").latest_seq == 201 * SLOTS


def test_a_picture_shown_from_the_end_of_a_long_transcript_can_be_read(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    add(path, claude, 1, 251)
    call = {"type": "tool_use", "id": "one", "name": "Read", "input": {"file_path": "/srv/shot"}}
    result = {"type": "tool_result", "tool_use_id": "one", "content": [image_block(PNG)]}
    with path.open("a") as f:
        f.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [call]}}) + "\n")
        f.write(json.dumps({"type": "user", "message": {"role": "user", "content": [result]}}) + "\n")
    add(path, claude, 253, 300)
    shown = Transcripts().conversation("s", str(path), 0, 400, "claude-jsonl")
    (tool,) = (i for i in shown.items if i.kind == "tool")
    assert tool.media and tool.media[0].index == 0
    assert Transcripts().inline(str(path), tool.seq, 0, "claude-jsonl") == image_block(PNG)["source"]["data"]


@pytest.mark.parametrize("key", ["claude-jsonl", "codex-rollout"])
def test_a_thought_shown_from_the_end_of_a_long_transcript_is_read_whole_after_a_restart(
    tmp_path: Path, key: str
) -> None:
    path = tmp_path / "t.jsonl"
    row = claude if key == "claude-jsonl" else codex
    add(path, row, 1, 251)
    content = [{"type": "thinking", "thinking": "Look first\n\nthen write", "signature": "c2ln"}]
    thought = json.dumps({"type": "assistant", "message": {"role": "assistant", "content": content}}) + "\n"
    if key == "codex-rollout":
        thought = rec("response_item", type="reasoning", summary=[{"text": "Look first\n\nthen write"}])
    with path.open("a") as f:
        f.write(thought)
    add(path, row, 252, 300)
    (item,) = Transcripts().conversation("s", str(path), 0, 400, key).thoughts
    assert item.thought
    whole = Transcripts().thinking("s", str(path), item.seq, item.thought, key)
    assert whole == Thinking(text="Look first\n\nthen write")


def test_a_search_hit_names_the_item_the_conversation_shows(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    add(path, claude, 1, 301)
    hits = {int(r.text.split()[1]): r.seq for r in claude_rows(path.read_bytes().splitlines(), 1)}
    shown = Transcripts().conversation("s", str(path), 0, 400, "claude-jsonl")
    assert numbers(shown) == {n: hits[n] for n in numbers(shown)}
    # Read where it is, it has the number it has among the latest.
    window = Transcripts().window("s", str(path), hits[290], 5, "claude-jsonl")
    assert numbers(window) == {n: numbers(shown)[n] for n in range(290, 295)}
