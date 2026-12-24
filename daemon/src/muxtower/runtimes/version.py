"""The version of an agent's CLI installed here, as it says it (`binary --version`)."""

import logging
import re
import subprocess
from collections.abc import Callable, Sequence

logger = logging.getLogger(__name__)

VERSION = re.compile(r"\d+(?:\.\d+)+")
TIMEOUT_SECONDS = 5
Run = Callable[[Sequence[str]], str]


def run_version(argv: Sequence[str]) -> str:
    done = subprocess.run(list(argv), capture_output=True, text=True, timeout=TIMEOUT_SECONDS, check=False)  # noqa: S603
    return done.stdout


def version_of(binary: str, args: Sequence[str], run: Run = run_version) -> str | None:
    """The first dotted number of `binary args`; None when it has no such arguments, says none, or cannot be asked."""
    if not args:
        return None
    try:
        found = VERSION.search(run([binary, *args]))
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("could not ask %s for its version: %s", binary, exc)
        return None
    return found.group(0) if found else None


def at_least(version: str, other: str) -> bool:
    """Whether `version` is `other` or later, number by number ("0.149" is "0.149.0")."""
    a, b = ([int(n) for n in v.split(".")] for v in (version, other))
    size = max(len(a), len(b))
    return a + [0] * (size - len(a)) >= b + [0] * (size - len(b))
