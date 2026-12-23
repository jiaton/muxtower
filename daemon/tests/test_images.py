"""Images sent with a message: pasted into a terminal as the paths of files saved here, sent inside the
message over Remote Control, refused where a session takes none."""

import base64
import os
import stat
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from muxtower.attachments.routes import FILENAME_HEADER
from muxtower.sources.remote_control.adapter import AnthropicRemoteControl
from muxtower.terminal import service as terminal_service
from muxtower.terminal.images import KEEP_SECONDS, ImageDrop
from muxtower.terminal.models import ImageInput
from tests.fakes import FakeTmux

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
IMAGE = {"media_type": "image/png", "data": base64.b64encode(PNG).decode()}


def test_a_terminal_gets_the_saved_images_pasted_ahead_of_the_words(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(terminal_service, "PASTE_SECONDS", 0)
    pane = tmux.add_pane("default", "work", "claude")
    app.state.monitor.tick()
    session = client.get("/v1/sessions", headers=auth).json()[0]
    assert session["capabilities"]["images"]
    body = {"text": "what is this?", "enter": True, "images": [IMAGE, IMAGE]}
    assert client.post(f"/v1/sessions/{session['id']}/input", json=body, headers=auth).status_code == 204
    (kind, path), (kind2, _), *rest = pane.sent
    assert (kind, kind2) == ("paste", "paste") and rest == [("text", "what is this?"), ("key", "Enter")]
    saved = Path(path)
    assert saved.read_bytes() == PNG and saved.suffix == ".png" and stat.S_IMODE(saved.stat().st_mode) == 0o600

    pane.sent.clear()  # just a picture
    assert client.post(f"/v1/sessions/{session['id']}/input", json={"text": "", "enter": True, "images": [IMAGE]},
                       headers=auth).status_code == 204  # fmt: skip
    assert [k for k, _ in pane.sent] == ["paste", "key"]
    bad = {"text": "x", "images": [{"media_type": "image/svg+xml", "data": "PHN2Zz4="}]}
    assert client.post(f"/v1/sessions/{session['id']}/input", json=bad, headers=auth).status_code == 422
    alone = {"key": "Enter", "images": [IMAGE]}
    assert client.post(f"/v1/sessions/{session['id']}/input", json=alone, headers=auth).status_code == 422


def test_remote_control_gets_the_images_inside_the_message() -> None:
    sent: list[Any] = []

    class Client:
        def send_events(self, session_id: str, events: list[dict[str, Any]]) -> None:
            sent.append((session_id, events))

    adapter = AnthropicRemoteControl.__new__(AnthropicRemoteControl)
    adapter._client, adapter._lock = Client(), threading.Lock()  # type: ignore[assignment]
    adapter.send_message("cse_1", "what is this?", [ImageInput.model_validate(IMAGE)])
    ((sid, (event,)),) = sent
    content = event["message"]["content"]
    assert sid == "cse_1" and [b["type"] for b in content] == ["image", "text"]
    assert content[0]["source"] == {"type": "base64", **IMAGE} and content[1]["text"] == "what is this?"


def test_image_only_fallback_text_for_runtimes_that_detach_pasted_images(
    app: FastAPI, client: TestClient, auth: dict[str, str], tmux: FakeTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(terminal_service, "PASTE_SECONDS", 0)
    agy_pane = tmux.add_pane("default", "agy-work", "agy")
    codex_pane = tmux.add_pane("default", "codex-work", "codex")
    app.state.monitor.tick()
    by_runtime = {s["runtime"]: s["id"] for s in client.get("/v1/sessions", headers=auth).json()}
    agy_id, codex_id = by_runtime["antigravity"], by_runtime["codex"]

    # Antigravity: image-only (empty or whitespace text) injects runtime image_only_text before Enter.
    for empty_text in ("", "   \t "):
        agy_pane.sent.clear()
        res = client.post(
            f"/v1/sessions/{agy_id}/input", json={"text": empty_text, "enter": True, "images": [IMAGE]}, headers=auth
        )
        assert res.status_code == 204
        assert [k for k, _ in agy_pane.sent] == ["paste", "text", "key"]
        assert agy_pane.sent[1:] == [("text", "[Image]"), ("key", "Enter")]

    # Antigravity: non-empty text or enter=False never injects fallback text.
    agy_pane.sent.clear()
    res = client.post(
        f"/v1/sessions/{agy_id}/input", json={"text": "look at this", "enter": True, "images": [IMAGE]}, headers=auth
    )
    assert res.status_code == 204
    assert agy_pane.sent[1:] == [("text", "look at this"), ("key", "Enter")]

    agy_pane.sent.clear()
    res = client.post(
        f"/v1/sessions/{agy_id}/input", json={"text": "", "enter": False, "images": [IMAGE]}, headers=auth
    )
    assert res.status_code == 204
    assert [k for k, _ in agy_pane.sent] == ["paste"]

    # Antigravity: image + file attachment already populates the box with the file path; no fallback needed.
    agy_pane.sent.clear()
    up = client.post(
        f"/v1/sessions/{agy_id}/attachments",
        content=b"hello",
        headers={**auth, FILENAME_HEADER: "notes.txt", "Content-Type": "text/plain"},
    )
    assert up.status_code == 201
    res = client.post(
        f"/v1/sessions/{agy_id}/input",
        json={"text": "", "enter": True, "images": [IMAGE], "attachments": [up.json()["id"]]},
        headers=auth,
    )
    assert res.status_code == 204
    assert [k for k, _ in agy_pane.sent] == ["paste", "paste", "key"]

    # Codex (like Claude Code): no fallback text configured, submits image-only directly.
    codex_pane.sent.clear()
    res = client.post(
        f"/v1/sessions/{codex_id}/input", json={"text": "", "enter": True, "images": [IMAGE]}, headers=auth
    )
    assert res.status_code == 204
    assert [k for k, _ in codex_pane.sent] == ["paste", "key"]


def test_a_picture_sent_again_is_never_written_over_while_it_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drop, image = ImageDrop(tmp_path / "images"), ImageInput.model_validate(IMAGE)
    path = drop.save(image)
    with path.open("rb") as reading:  # as an agent does, while the same picture is sent once more
        assert drop.save(image) == path
        assert os.fstat(reading.fileno()).st_ino != path.stat().st_ino  # another file took its name, whole
        assert reading.read() == PNG
    assert path.read_bytes() == PNG and stat.S_IMODE(path.stat().st_mode) == 0o600

    def full(_: object, __: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(OSError):  # a save that fails leaves the one there as it was, and nothing half-written
        drop.save(image)
    assert [p.name for p in drop.directory.iterdir()] == [path.name] and path.read_bytes() == PNG


def test_pruning_passes_over_a_picture_another_send_just_pruned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drop = ImageDrop(tmp_path)
    old = [tmp_path / f"{n}.png" for n in range(3)]
    for path in old:
        path.write_bytes(PNG)
        os.utime(path, (0, path.stat().st_mtime - KEEP_SECONDS - 60))
    is_file, gone = Path.is_file, []

    def pruned_meanwhile(path: Path) -> bool:
        found = is_file(path)
        if found and not gone:  # the first one looked at goes between two looks at it
            gone.append(path)
            path.unlink()
        return found

    monkeypatch.setattr(Path, "is_file", pruned_meanwhile)
    saved = drop.save(ImageInput.model_validate(IMAGE))
    assert len(gone) == 1 and list(tmp_path.iterdir()) == [saved]  # the other old ones went too
