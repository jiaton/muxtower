"""Whether an agent's own settings files send its requests somewhere a side question would not go: another API
address, another provider, or a key of their own. Read-only: names and presence, never a value kept, logged or shown."""

import json
import stat
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path

from muxtower.tokens.compact import MAX_BYTES, located


class Unreadable(Exception):
    """A settings file is there and does not say: not read, too large, or not what it should hold."""


@dataclass(frozen=True)
class ProviderSettings:
    """Where an agent keeps them: JSON files (`{home}/…`, `{cwd}/…`), the table of variables it sets for itself,
    and the keys that by themselves name another login."""

    files: Sequence[str]
    env: str
    keys: Sequence[str]


def _read(path: Path) -> dict[str, object]:
    try:
        found = path.stat()
        if not stat.S_ISREG(found.st_mode) or found.st_size > MAX_BYTES:
            raise Unreadable
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, NotADirectoryError):
        return {}
    except (OSError, ValueError, RecursionError):
        raise Unreadable from None
    if not isinstance(data, dict):
        raise Unreadable
    return data


def names_provider(where: ProviderSettings, names: Collection[str], home: Path, cwd: str | None) -> bool:
    """Blocking. Whether any of the files sets one of `names` (variables) or of the keys to something. Every file is
    read, whichever wins in the agent: a side question reads none of them. `Unreadable`: one could not be told."""
    for pattern in where.files:
        path = located(pattern, home, cwd)
        if path is None:
            continue
        data = _read(path)
        env = data.get(where.env)
        if env is not None and not isinstance(env, dict):
            raise Unreadable
        if any((env or {}).get(name) not in (None, "") for name in names):
            return True
        if any(data.get(key) not in (None, "") for key in where.keys):
            return True
    return False
