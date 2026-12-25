"""The pictures of the owner's held messages (`held.py`): one file each under the state directory (`held/`, 0700, each
file 0600), named by its content. A message names its files, so neither memory nor its row holds the pictures.

No age limit: a file is there for as long as anything names it, a message in memory (also one being sent) or a row in
the database as last written, and goes with the last of them. Written before the row that names it and deleted after the
row that no longer does, so whatever a crash leaves between the two is a file no row names: deleted at the next start,
once every row was read."""

import base64
import errno
import hashlib
import logging
import os
import re
import secrets
import stat
import threading
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path

from muxtower.errors import Conflict, TooLarge, Unavailable
from muxtower.sessions.held import HeldMessage
from muxtower.terminal.images import EXTENSIONS, decoded
from muxtower.terminal.models import MAX_IMAGE_BASE64, ImageInput, SendInput

logger = logging.getLogger("muxtower.held")

NAME = re.compile(r"[0-9a-f]{64}\.(png|jpg|gif|webp)")
PART = re.compile(r"\.[0-9a-f]{64}\.(png|jpg|gif|webp)\.[0-9a-f]{8}\.part")
TYPES = {extension: media_type for media_type, extension in EXTENSIONS.items()}
MAX_BYTES = 200 * 1024 * 1024  # of all that is held here, for a new message; never for one held already


class PictureMissing(Conflict):
    """A held message's picture is not there any more, or is not what it was."""

    def __init__(self) -> None:
        super().__init__(
            "a picture of this message is no longer on its machine, or is damaged: nothing was sent. "
            "Cancel it and send it again"
        )


class PictureUnreadable(Unavailable):
    """A held message's picture cannot be read now; it may be in a moment."""

    def __init__(self) -> None:
        super().__init__("a picture of this message cannot be read on its machine now: nothing was sent. Try again")


class HeldPictures:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        # Guards the three below and a file's deletion, never a read or a write of one: those can take long.
        self._lock = threading.Lock()
        self._named: Counter[str] = Counter()  # by messages in memory, one for each time a message names it
        self._rows: dict[str, frozenset[str]] = {}  # by each session's rows, as last written
        self._sizes: dict[str, int] = {}
        self._counted = True

    def start(self, rows: Mapping[str, Collection[str]]) -> set[str] | None:
        """What the rows name, every one of them read: any other file here goes. Those there; None: not known."""
        with self._lock:
            self._rows = {session_id: frozenset(names) for session_id, names in rows.items() if names}
            wanted = frozenset().union(*self._rows.values())
            try:
                entries = os.scandir(self.directory)
            except FileNotFoundError:
                return set()
            except OSError as exc:
                self._unknown(exc)
                return None
            try:
                with entries:
                    for entry in entries:
                        try:
                            if PART.fullmatch(entry.name) or (NAME.fullmatch(entry.name) and entry.name not in wanted):
                                os.unlink(entry.path)
                            elif entry.name in wanted:
                                info = entry.stat(follow_symlinks=False)
                                if stat.S_ISREG(info.st_mode):
                                    self._sizes[entry.name] = info.st_size
                        except FileNotFoundError:
                            continue  # this one disappeared, still count the others
                        except OSError as exc:
                            self._unknown(exc)
            except OSError as exc:
                self._unknown(exc)
            return set(self._sizes) if self._counted else None

    def _unknown(self, exc: OSError) -> None:
        if self._counted:
            logger.warning("held picture space cannot be counted: %s", exc.strerror)
        self._counted = False

    def keep(self, images: Sequence[ImageInput], *, new: bool = True) -> tuple[str, ...]:
        """Written here, each named once more until `let_go`. TooLarge past `MAX_BYTES`, for a `new` message only;
        Unavailable when they cannot be written. Nothing of them is kept then."""
        data: dict[str, bytes] = {}
        ordered = []
        for image in images:
            content = decoded(image)
            name = _name(content, image.media_type)
            data[name] = content
            ordered.append(name)
        names = tuple(ordered)
        with self._lock:
            more = {name: len(content) for name, content in data.items() if len(content) > self._sizes.get(name, -1)}
            growth = sum(size - self._sizes.get(name, 0) for name, size in more.items())
            if new and more and not self._counted:
                raise Unavailable("held picture space cannot be counted on this machine: nothing was sent")
            if new and growth and sum(self._sizes.values()) + growth > MAX_BYTES:
                raise TooLarge(
                    f"the pictures of held messages would take over {MAX_BYTES // (1024 * 1024)} MB on their machine: "
                    "send or cancel one of those first"
                )
            self._sizes.update(more)
            self._named.update(names)
        try:
            for name, content in data.items():
                self._write(name, content)  # also one there already: another message may only be about to write it
        except OSError as exc:
            self.let_go(names)
            raise Unavailable(f"the pictures could not be kept on their machine ({exc.strerror}): not sent") from exc
        return names

    def _write(self, name: str, content: bytes) -> None:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        part = self.directory / f".{name}.{secrets.token_hex(4)}.part"
        try:
            with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                out.write(content)
                out.flush()
                os.fsync(out.fileno())
            os.replace(part, self.directory / name)
        except BaseException:
            part.unlink(missing_ok=True)
            raise

    def name(self, names: Iterable[str]) -> None:
        """Named by one more message in memory: one read back at start."""
        with self._lock:
            self._named.update(names)

    def let_go(self, names: Collection[str]) -> None:
        """One message that named them is gone: sent, or dropped."""
        with self._lock:
            self._named.subtract(names)
            self._delete(names)

    def writing(self, session_id: str, names: Collection[str]) -> None:
        """Its rows are about to be written: until `written` they may name what they did or `names`."""
        if names:
            with self._lock:
                self._rows[session_id] = self._rows.get(session_id, frozenset()) | frozenset(names)

    def written(self, session_id: str, names: Collection[str]) -> None:
        with self._lock:
            before = self._rows.pop(session_id, frozenset())
            if names:
                self._rows[session_id] = frozenset(names)
            self._delete(before)

    def _delete(self, names: Iterable[str]) -> None:
        """Under the lock: those of them that nothing names."""
        for name in set(names):
            if self._named[name] > 0 or any(name in row for row in self._rows.values()):
                continue
            del self._named[name]
            if NAME.fullmatch(name):
                try:
                    (self.directory / name).unlink(missing_ok=True)
                except OSError as exc:  # deleted at the next start
                    logger.warning("a held picture could not be deleted: %s", exc.strerror)
                    continue  # keep its size charged until the next scan
            self._sizes.pop(name, None)

    def read(self, names: Iterable[str]) -> list[ImageInput]:
        """Each whole and as it was; PictureMissing or PictureUnreadable."""
        return [self._read(name) for name in names]

    def _read(self, name: str) -> ImageInput:
        if not NAME.fullmatch(name):  # from a row, which is not trusted to name a file elsewhere
            raise PictureMissing
        try:
            fd = os.open(self.directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as file:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise PictureMissing
                content = file.read(MAX_IMAGE_BASE64)
        except OSError as exc:
            if exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.EISDIR):
                raise PictureMissing from exc
            raise PictureUnreadable from exc
        media_type = TYPES[name.rpartition(".")[2]]
        if _name(content, media_type) != name:
            raise PictureMissing
        return ImageInput.model_validate({"media_type": media_type, "data": base64.b64encode(content).decode()})


def _name(content: bytes, media_type: str) -> str:
    return f"{hashlib.sha256(content).hexdigest()}.{EXTENSIONS[media_type]}"


def whole(message: HeldMessage, pictures: HeldPictures | None) -> SendInput:
    """The one way from a held message to what is sent: with its pictures, read now, or not at all."""
    if message.unresolved:
        raise PictureMissing
    images = list(message.copies)
    if message.pictures:
        if pictures is None:
            raise PictureMissing
        images += pictures.read(message.pictures)
    return SendInput(
        text=message.text, enter=message.enter, dialog_rule=message.dialog_rule, after_error=message.after_error,
        images=images, attachments=list(message.attachments),
    )  # fmt: skip
