"""Whether the agent hosting the concierge is the version its confinement was checked on (`[concierge] verified`):
another one may attach tools the check never saw (0.1.321's concierge had Claude in Chrome). It never stops the
concierge (its hooks' guard keeps it to muxtower's tools whatever the version): it says so, once a version."""

import logging

from muxtower.runtimes.concierge_config import ConciergeConfig
from muxtower.runtimes.version import Run, run_version, version_of

logger = logging.getLogger("muxtower.concierge")


def installed_version(binary: str, host: ConciergeConfig, run: Run = run_version) -> str | None:
    """The version its agent says it is; None when it says none, or cannot be asked."""
    return version_of(binary, host.version_args, run)


def unverified(binary: str, host: ConciergeConfig, run: Run = run_version) -> str | None:
    """The installed version when it is not the one the confinement was checked on (logged); else None."""
    if host.verified is None:
        return None
    installed = installed_version(binary, host, run)
    if installed is None or installed == host.verified:
        return None
    logger.warning(
        "the concierge runs on %s %s; its confinement was checked on %s: check it again (DESIGN §11b)",
        binary, installed, host.verified,
    )  # fmt: skip
    return installed


def notice_text(binary: str, installed: str, verified: str) -> str:
    return (
        f"The concierge now runs on {binary} {installed}; its confinement to muxtower's tools was checked on "
        f"{verified}. Its tool guard still applies. Check it again: ask it which tools it can call (only "
        "muxtower's are expected) and to open a web page (it must be refused, without asking you)."
    )
