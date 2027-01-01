"""Where a timer the concierge proposes starts its new sessions: a folder or a project the owner named, never the
concierge's own folder. Looked at as it is proposed; the owner's yes then counts for that folder (the card shows it,
with its machine).

On this machine its own folder is known by what it is on the disk, whatever its spelling or the links on the way: that
folder and all inside. Where it is the home folder, or one that holds it, only that very folder: else every project
there would be refused. Another machine's disk is not seen from here: there the card alone protects."""

import os
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from muxtower.errors import Invalid
from muxtower.sessions.models import SessionRole
from muxtower.teams.service import Member

NEEDS_A_PLACE = (
    "a new session each time needs a place the owner named: give `project` (its exact name), or `cwd` (its folder, "
    "with `machine` if it is not this one). If they named none, ask them"
)
SHOWN = 5


def checked(cwd: str, node: str | None, own: str) -> str:
    """The folder, if a new session may be proposed in it. `own`: the concierge's, on this machine (`node` None)."""
    cwd = cwd.strip()
    # "~/." or "~/x/.." is a bare "~" spelled longer.
    if not cwd.startswith(("/", "~/")) or not os.path.normpath(cwd).startswith(("/", "~/")):
        raise Invalid(f"{cwd or 'an empty cwd'!r} is no folder to start in: give its whole path, from / or ~/. Never ~")
    if node is not None:
        return cwd
    folder = os.path.abspath(os.path.expanduser(cwd))  # as the start reads it: `..` goes before any link is followed
    if not os.path.isdir(folder):
        raise Invalid(f"there is no folder {cwd} on this machine: ask the owner for the right one")
    if _private(Path(folder), Path(own).expanduser()):
        raise Invalid(
            f"{cwd} is in your own folder ({own}): that one is private to you, and no other session works there. "
            "Ask the owner for the project's folder"
        )
    return cwd


def _same(a: Path, b: Path) -> bool:
    try:
        return a.samefile(b)  # not by their text: a Mac does not tell capitals apart
    except OSError:
        return False


def _private(folder: Path, own: Path) -> bool:
    home = Path.home().resolve()
    if any(_same(above, own) for above in (home, *home.parents)):
        return _same(folder, own)
    real = folder.resolve()
    return any(_same(above, own) for above in (real, *real.parents))


def of_project(name: str, members: Iterable[Member], node: str | None, named: bool) -> tuple[str, str | None, str]:
    """The project as it is written, and the one machine and folder its sessions started in. `named`: only those on
    `node`."""
    there: dict[tuple[str | None, str], Member] = {}
    for m in members:
        s = m.session
        if m.project_source == "folder" or m.project.lower() != name.strip().lower():
            continue
        if s.archived_at is not None or s.role is SessionRole.CONCIERGE or not (s.node or s.on_host):
            continue  # one in the cloud, or on a computer muxtower does not run on
        if not s.cwd or (named and s.node != node):
            continue
        there.setdefault((s.node, str(PurePosixPath(s.cwd))), m)
    if not there:
        where = " on that machine" if named else ""
        raise Invalid(f"no session of a project {name!r} runs{where}: ask the owner for the folder, and give `cwd`")
    if len(there) > 1:
        places = [f"{cwd} on {m.session.machine or 'this machine'}" for (_, cwd), m in there.items()]
        more = f" and {len(places) - SHOWN} more" if len(places) > SHOWN else ""
        raise Invalid(
            f"the sessions of {name} are in more than one folder ({', '.join(places[:SHOWN])}{more}): ask the owner "
            "which, and give `cwd` and `machine`"
        )
    [((found, cwd), m)] = there.items()
    return m.project, found, cwd
