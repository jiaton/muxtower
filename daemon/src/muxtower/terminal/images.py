"""Images sent with a message to an agent on this machine: saved under the state directory, then pasted into its
terminal as their paths, which Claude Code (and Codex) take for the images themselves, or named to Codex's
app-server (`sources/codex/service.py`). Kept a day."""

import base64
import binascii
import hashlib
import os
import secrets
import time
from pathlib import Path

from muxtower.errors import Invalid
from muxtower.terminal.models import ImageInput

EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}
KEEP_SECONDS = 86_400


def decoded(image: ImageInput) -> bytes:
    try:
        return base64.b64decode(image.data, validate=True)
    except binascii.Error as exc:
        raise Invalid("an image is not base64") from exc


class ImageDrop:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def save(self, image: ImageInput) -> Path:
        data = decoded(image)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._prune()
        path = self.directory / f"{hashlib.sha256(data).hexdigest()[:20]}.{EXTENSIONS[image.media_type]}"
        # Named by its content, so the same picture sent again is the same file, which an agent may be reading:
        # written beside it, then put in its place whole.
        part = self.directory / f".{path.name}.{secrets.token_hex(4)}.part"
        try:
            with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                out.write(data)
            os.replace(part, path)
        except OSError:
            part.unlink(missing_ok=True)
            raise
        return path

    def _prune(self) -> None:
        old = time.time() - KEEP_SECONDS
        for path in self.directory.iterdir():
            try:
                if path.is_file() and path.stat().st_mtime < old:
                    path.unlink()
            except FileNotFoundError:  # another send pruned it meanwhile
                continue
