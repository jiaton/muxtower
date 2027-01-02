"""What the built app is, to the byte. The app itself is not here yet: once it is built, its zip lies beside this file
and its digests are `HELPER`. From then on they never change: macOS knows the app by them."""

import hashlib
import io
import zipfile
from dataclasses import dataclass

APP = "muxtower helper.app"
CONTENTS = f"{APP}/Contents"
DIRECTORIES = (APP, CONTENTS, f"{CONTENTS}/MacOS", f"{CONTENTS}/_CodeSignature")
MEMBERS = (
    (f"{CONTENTS}/Info.plist", 0o644),
    (f"{CONTENTS}/MacOS/muxtower helper", 0o755),
    (f"{CONTENTS}/_CodeSignature/CodeResources", 0o644),
)
LIMIT = 1024 * 1024


class Unsafe(Exception):
    """Not exactly the pinned app: it is not used."""


def require(ok: bool) -> None:
    if not ok:
        raise Unsafe


@dataclass(frozen=True)
class Pin:
    size: int
    sha256: str

    @classmethod
    def of(cls, data: bytes) -> "Pin":
        return cls(len(data), hashlib.sha256(data).hexdigest())


@dataclass(frozen=True)
class Manifest:
    archive: Pin
    members: tuple[Pin, Pin, Pin]

    def verify(self, data: bytes) -> tuple[bytes, ...]:
        require(len(data) <= LIMIT and Pin.of(data) == self.archive)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            require(not archive.comment and len(entries) == len(MEMBERS) == len(self.members))
            result = []
            for entry, (name, mode), pin in zip(entries, MEMBERS, self.members, strict=True):
                require(
                    entry.orig_filename == name
                    and entry.create_system == 3
                    and entry.external_attr == (0o100000 | mode) << 16
                    and not (entry.flag_bits or entry.extra or entry.comment)
                    and entry.compress_type == zipfile.ZIP_STORED
                    and 0 < entry.file_size == entry.compress_size == pin.size <= LIMIT
                )
                member = archive.read(entry)
                require(Pin.of(member) == pin)
                result.append(member)
            return tuple(result)


ARCHIVE = "helper.zip"  # beside this file, once built
HELPER: Manifest | None = None  # its digests: filled in with it
