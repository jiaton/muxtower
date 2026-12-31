"""A file an agent links in its reply, opened for the owner (`sessions/linked_reading.py`, `linked_routes.py`): by a
link of that one reply only, for a paired device only, sent as bytes to save. Fakes and made-up files only."""

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.auth import deps
from muxtower.hooks.ports import SESSION_TOKEN_PREFIX
from muxtower.sessions import linked_reading
from tests.command_client import command_client
from tests.media_fakes import PNG, phone, said, session_app, text, tool_result, tool_use


class Told:
    """One Claude Code session in `work`, whose transcript the test wrote."""

    def __init__(self, tmp_path: Path, *lines: str) -> None:
        self.work = tmp_path / "work"
        self.work.mkdir(exist_ok=True)
        self.app: FastAPI = session_app(tmp_path, "".join(lines), self.work)
        self.transcript = tmp_path / "box.jsonl"
        self.client: TestClient = phone(self.app)
        (listed,) = self.client.get("/v1/sessions").json()
        self.sid: str = listed["id"]

    def items(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = self.client.get(f"/v1/sessions/{self.sid}/conversation").json()["items"]
        return found

    def ask(self, link: str, seq: int | None = None, client: TestClient | None = None) -> Any:
        seq = self.items()[-1]["seq"] if seq is None else seq
        return (client or self.client).post(f"/v1/sessions/{self.sid}/items/{seq}/file", json={"link": link})

    def content(self, link: str, tag: str, client: TestClient | None = None) -> Any:
        url = f"/v1/sessions/{self.sid}/items/{self.items()[-1]['seq']}/file/content"
        return (client or self.client).post(url, json={"link": link, "tag": tag})


def test_a_linked_file_is_told_of_then_sent(tmp_path: Path) -> None:
    told = Told(tmp_path, said("user", text("go")), said("assistant", text("Done: [notes](notes%201.md)")))
    (told.work / "notes 1.md").write_text("# Notes")
    found = told.ask("notes%201.md")
    assert found.status_code == 200 and found.headers["cache-control"] == "private, no-store"
    info = found.json()
    tag = info.pop("tag")
    assert info == {
        "path": str(told.work / "notes 1.md"), "name": "notes 1.md", "size": 7, "max_size": 25 * 1024 * 1024,
        "kind": "markdown", "media_type": None,
    }  # fmt: skip
    sent = told.content("notes%201.md", tag)
    assert (sent.status_code, sent.content) == (200, b"# Notes")
    listed = told.client.get(f"/v1/sessions/{told.sid}").json()
    assert listed["capabilities"]["linked_files"] is True


@pytest.mark.parametrize(
    ("name", "data"),
    [("a.html", b"<script>1</script>"), ("a.svg", b"<svg/>"), ("a.pdf", b"%PDF-1.7"), ("a.png", PNG), ("empty", b"")],
)
def test_whatever_it_is_it_is_sent_as_bytes_to_save(tmp_path: Path, name: str, data: bytes) -> None:
    told = Told(tmp_path, said("assistant", text(f"[it]({name})")))
    (told.work / name).write_bytes(data)
    sent = told.content(name, told.ask(name).json()["tag"])
    assert sent.content == data
    assert {k: sent.headers[k] for k in (
        "content-type", "content-disposition", "x-content-type-options", "content-security-policy", "cache-control",
        "content-length",
    )} == {
        "content-type": "application/octet-stream", "content-disposition": f"attachment; filename*=UTF-8''{name}",
        "x-content-type-options": "nosniff", "content-security-policy": "sandbox; default-src 'none'",
        "cache-control": "private, no-store", "content-length": str(len(data)),
    }  # fmt: skip


def test_only_a_link_of_that_one_reply(tmp_path: Path) -> None:
    told = Told(
        tmp_path,
        said("user", text("look at [a](a.txt)")),
        said("assistant", text("Reading [b](b.txt)"), tool_use("t1", "Read", {"file_path": "a.txt"})),
        said("user", tool_result("t1", text("[a](a.txt)"))),
        said("assistant", text("Not `[a](a.txt)`, nor:\n\n> [a](a.txt)")),
    )
    for name in ("a.txt", "b.txt"):
        (told.work / name).write_text(name)
    items = told.items()
    reply = next(i["seq"] for i in items if i["kind"] == "reply")
    assert told.ask("b.txt", reply).status_code == 200
    for item in items:  # in the prompt, the tool's output, code, a quote: nowhere
        refused = told.ask("a.txt", item["seq"])
        assert (refused.status_code, refused.json()["detail"]) == (404, "Not a link in this reply")
        if item["seq"] != reply:
            assert told.ask("b.txt", item["seq"]).status_code == 404
    assert told.ask("b.txt", reply + 1000).status_code == 404
    assert told.ask(str(told.work / "a.txt"), reply).status_code == 404


def test_a_reply_further_back_is_read_where_it_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    told = Told(tmp_path, said("assistant", text("[a](a.txt)")), *(said("assistant", text(f"{n}")) for n in range(9)))
    (told.work / "a.txt").write_text("a")
    seq = told.items()[0]["seq"]
    monkeypatch.setattr(linked_reading, "ITEMS", 2)
    assert told.ask("a.txt", seq).status_code == 200


def test_after_clear_a_link_found_before_is_not_found_again(tmp_path: Path) -> None:
    from muxtower.sessions.monitor import Monitor
    from tests.test_linking import FakeProcesses

    told = Told(tmp_path, said("assistant", text("[a](a.txt)")))
    (told.work / "a.txt").write_text("a")
    seq = told.items()[0]["seq"]
    assert told.ask("a.txt", seq).status_code == 200
    cleared = tmp_path / "cleared.jsonl"
    cleared.write_text(said("assistant", text("Fresh.")))
    Monitor(told.app.state.sessions, FakeProcesses({}, {4242: str(cleared)})).tick()
    assert [i["text"] for i in told.items()] == ["Fresh."] and told.items()[0]["seq"] == seq
    assert told.ask("a.txt", seq).status_code == 404


def test_the_pieces_of_one_file_do_not_parse_its_reply_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    told = Told(tmp_path, said("assistant", text("[a](a.txt)")))
    (told.work / "a.txt").write_bytes(b"a" * 3_000_000)
    parsed: list[str] = []
    real = linked_reading.linked_path
    monkeypatch.setattr(linked_reading, "linked_path", lambda *a: parsed.append(a[1]) or real(*a))
    sent = told.content("a.txt", told.ask("a.txt").json()["tag"])
    assert len(sent.content) == 3_000_000 and parsed == ["a.txt"]


def test_only_a_paired_device_asks(tmp_path: Path) -> None:
    told = Told(tmp_path, said("assistant", text("[a](a.txt)")))
    (told.work / "a.txt").write_text("a")
    tag = told.ask("a.txt").json()["tag"]
    with told.app.state.sessions.repo.db.connect() as conn:  # the agent's own token
        conn.execute("UPDATE sessions SET hook_token_hash = ?", (hashlib.sha256(b"t").hexdigest(),))
    assert told.app.state.sessions.holds_token(told.sid, "t")
    for client, status in (
        (command_client(told.app), 409),
        (TestClient(told.app), 401),
        (TestClient(told.app, headers={"Authorization": "Bearer t"}), 401),
        (TestClient(told.app, headers={"Authorization": f"Bearer {SESSION_TOKEN_PREFIX}{told.sid}.t"}), 401),
    ):
        assert told.ask("a.txt", client=client).status_code == status
        assert told.content("a.txt", tag, client=client).status_code == status


def test_the_command_is_refused_even_where_it_may_post(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """By the routes themselves, not only by the list of what the command may change."""
    told = Told(tmp_path, said("assistant", text("[a](a.txt)")))
    (told.work / "a.txt").write_text("a")
    tag = told.ask("a.txt").json()["tag"]
    routes = {("POST", f"/v1/sessions/{{session_id}}/items/{{seq}}/{end}") for end in ("file", "file/content")}
    monkeypatch.setattr(deps, "CLI_WRITES", deps.CLI_WRITES | routes)
    command = command_client(told.app)
    assert told.ask("a.txt", client=command).status_code == 409
    assert told.content("a.txt", tag, client=command).status_code == 409


def test_no_path_in_an_address_or_a_log_and_one_line_of_audit(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    told = Told(tmp_path, said("assistant", text("[a](sub/a.txt)")))
    (told.work / "sub").mkdir()
    (told.work / "sub" / "a.txt").write_bytes(b"x" * 1_500_000)
    operation = told.app.openapi()["paths"]
    for route in ("file", "file/content"):
        assert [p["name"] for p in operation[f"/v1/sessions/{{session_id}}/items/{{seq}}/{route}"]["post"]["parameters"]
                ] == ["session_id", "seq"]  # fmt: skip
    caplog.set_level(logging.INFO)
    told.content("sub/a.txt", told.ask("sub/a.txt").json()["tag"])
    lines = [r.getMessage() for r in caplog.records if r.name == "muxtower.audit"]
    assert lines == [f"phone linked-file session={told.sid} name=a.txt size=1500000"]
    assert not any("sub/a.txt" in r.getMessage() for r in caplog.records)


def test_a_file_that_grows_is_sent_as_long_as_it_was(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    told = Told(tmp_path, said("assistant", text("[a](a.log)")))
    log = told.work / "a.log"
    log.write_bytes(b"a" * 1_200_000)
    tag = told.ask("a.log").json()["tag"]
    real = os.pread

    def growing(fd: int, length: int, offset: int) -> bytes:
        with log.open("ab") as more:
            more.write(b"b" * 1000)
        return real(fd, length, offset)

    monkeypatch.setattr(os, "pread", growing)
    sent = told.content("a.log", tag)
    assert len(sent.content) == int(sent.headers["content-length"]) >= 1_200_000


@pytest.mark.parametrize("how", ["shorter", "replaced"])
def test_a_file_that_is_cut_or_replaced_on_the_way_breaks_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    told = Told(tmp_path, said("assistant", text("[a](a.log)")))
    log = told.work / "a.log"
    log.write_bytes(b"a" * 1_200_000)
    tag = told.ask("a.log").json()["tag"]
    real = told.app.state.directory.read_linked

    def then_changed(*args: Any) -> bytes:
        data = real(*args)
        if how == "shorter":
            os.truncate(log, 10)
        else:
            other = told.work / "other"
            other.write_bytes(b"b" * 1_200_000)
            os.replace(other, log)
        return data

    monkeypatch.setattr(told.app.state.directory, "read_linked", then_changed)
    sent = told.content("a.log", tag)
    assert len(sent.content) < int(sent.headers["content-length"]) and b"b" not in sent.content


def test_what_the_owner_is_told_when_it_does_not_open(tmp_path: Path) -> None:
    told = Told(tmp_path, said("assistant", text("[a](a.txt) [d](sub) [b](big)")))
    file = told.work / "a.txt"
    file.write_text("a")
    (told.work / "sub").mkdir()
    (told.work / "big").write_bytes(b"")
    os.truncate(told.work / "big", 26 * 1024 * 1024)
    big = told.ask("big").json()
    assert big["size"] > big["max_size"] and big["kind"] == "other"
    assert told.content("big", big["tag"]).status_code == 413
    assert (told.ask("sub").status_code, told.ask("sub").json()["detail"]) == (415, "That is a folder")
    tag = told.ask("a.txt").json()["tag"]
    os.replace(told.work / "big", file)
    changed = told.content("a.txt", tag)
    assert (changed.status_code, changed.json()["detail"]) == (409, "The file changed while it was read")
    file.unlink()
    gone = told.ask("a.txt")
    assert gone.status_code == 410 and gone.json()["detail"].startswith("File no longer there")


def test_an_archived_session_here_opens_its_files(tmp_path: Path) -> None:
    told = Told(tmp_path, said("assistant", text("[a](a.txt)")))
    (told.work / "a.txt").write_text("a")
    seq = told.items()[-1]["seq"]
    told.app.state.archiver.archive(told.sid)
    (listed,) = (s for s in told.client.get("/v1/sessions").json() if s["id"] == told.sid)
    assert listed["archived_at"] and listed["capabilities"]["linked_files"] is True
    assert told.ask("a.txt", seq).status_code == 200


def test_a_placement_on_another_machine_turns_it_off(tmp_path: Path) -> None:
    told = Told(tmp_path, said("assistant", text("[a](a.txt)")))
    (told.work / "a.txt").write_text("a")
    told.app.state.directory.marks.place(told.sid, "elsewhere", "/srv/web")
    listed = told.client.get(f"/v1/sessions/{told.sid}").json()
    assert listed["capabilities"]["linked_files"] is False
    refused = told.ask("a.txt")
    assert (refused.status_code, "cannot be opened from here" in refused.json()["detail"]) == (409, True)


def test_the_item_says_a_helper_wrote_it(tmp_path: Path) -> None:
    helper = json.loads(said("assistant", text("[a](a.txt)")))
    helper["parent_tool_use_id"] = "tu_1"
    told = Told(tmp_path, json.dumps(helper) + "\n", said("assistant", text("mine: [a](a.txt)")))
    (told.work / "a.txt").write_text("a")
    first, last = told.items()
    assert (first["helper"], last["helper"]) == (True, False)
    assert told.ask("a.txt", first["seq"]).status_code == 404
    assert told.ask("a.txt", last["seq"]).status_code == 200
