"""Which files the links of a reply name (`sessions/file_links.py`): the cases shared with the app, and what a hostile
reply costs."""

import json
import time
from pathlib import Path
from typing import Any

import pytest

from muxtower.sessions.file_links import LINK_CHARS, REPLY_CHARS, LinkedPath, linked_path, links_in, path_of

CASES: dict[str, Any] = json.loads(Path(__file__).with_name("file_links.json").read_text())


@pytest.mark.parametrize("case", CASES["links"], ids=lambda c: c["link"] or "empty")
def test_a_link_names_the_shared_list_s_path(case: dict[str, Any]) -> None:
    named = path_of(case["link"])
    assert named == (LinkedPath(case["path"], case.get("without_line")) if case["path"] is not None else None)


@pytest.mark.parametrize("case", CASES["replies"], ids=lambda c: c["name"])
def test_a_reply_links_the_shared_list_s_files(case: dict[str, Any]) -> None:
    named = [path_of(link) for link in links_in(case["reply"])]
    assert [n.path for n in named if n] == case["paths"]


def test_a_link_is_found_as_the_app_s_markdown_writes_it_and_no_other_is() -> None:
    reply = "See [a](笔记 1.md) [b](<笔记 1.md>) [c](a%23b.txt)"
    assert linked_path(reply, "%E7%AC%94%E8%AE%B0%201.md") == LinkedPath("笔记 1.md")
    assert linked_path(reply, "a%23b.txt") == LinkedPath("a#b.txt")
    assert linked_path(reply, "a#b.txt") is None  # the file `a`: not linked
    assert linked_path(reply, "/etc/hostname") is None
    assert linked_path("[a](https://example.com)", "https://example.com") is None


def test_the_path_is_the_reply_s_own() -> None:
    assert linked_path("[a](/srv/a.txt#L3)", "/srv/%61.txt") == LinkedPath("/srv/a.txt")


def test_too_long_is_not_read() -> None:
    assert path_of("a" * (LINK_CHARS + 1)) is None
    assert links_in("[a](/srv/a.txt)" + " " * REPLY_CHARS) == []


@pytest.mark.parametrize(
    "piece", ["[", "[a](", "![", "> ", "*a_", "<a", "`" * 3 + "\n", "[a](b)", "- " * 3 + "\n", "[a]: b\n", "|a", "~"]
)
def test_hostile_markdown_stays_quick(piece: str) -> None:
    reply = piece * (REPLY_CHARS // len(piece))
    began = time.process_time()
    links_in(reply)
    assert time.process_time() - began < 5
