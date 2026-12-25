"""What a pane muxtower starts runs first: `python -I -S secret_env.py <launch file> <folder> -- <agent argv…>`.

It reads the session's secrets (its hook token, its MCP token, `mcp_env` values) from the launch file the daemon
wrote for it (`sessions/launch_files.py`), removes the file, puts them in its environment and execs the agent,
which keeps its pid. So no secret is ever in an argv: tmux's `new-session -e KEY=VALUE` is one, which anyone on
the machine can read in /proc/*/cmdline.

It goes into the session's folder itself: tmux's `-c` starts what it is given in the home folder, without a word, when
it cannot. An agent never starts anywhere but in its folder; here, in its terminal, a folder that does not answer
holds nothing of the daemon, and what it may enter is what the agent may.

Standard library only (run with -I -S, like `hooks/relay.py`); it never prints a value or the file's contents.
A file that is not a regular file of this user's, readable by no one else, holding a JSON object of strings is
refused: the agent does not start, and the file is removed all the same.
"""

import json
import os
import stat
import sys

REFUSED = 127
NO_FOLDER = "muxtower: its folder "
GONE, SHUT, BROKEN = "is gone: pick another", "may not be entered: permission denied", "cannot be entered"
UNREADABLE = "muxtower: this session's launch file could not be read; start the session again"


def read_and_remove(path: str) -> dict[str, str]:
    """The values, the file gone: ValueError (or OSError) when it cannot be trusted."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        if os.path.lexists(path):
            os.unlink(path)  # a link in its place: never followed, never left
        raise
    try:
        info = os.fstat(fd)
        trusted = stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
        data = b""
        while trusted and (chunk := os.read(fd, 65536)):
            data += chunk
    finally:
        os.close(fd)
        os.unlink(path)
    if not trusted:
        raise ValueError("untrusted launch file")
    values = json.loads(data)
    if not isinstance(values, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in values.items()):
        raise ValueError("not a table of strings")
    return values


def folder_refused(said: str, folder: str) -> str | None:
    """Why nothing was started in `folder`, when a pane's last words are this wrapper's saying so."""
    text = "".join(said.split())  # the terminal wraps it anywhere
    if not text.startswith("".join(NO_FOLDER.split())):
        return None
    why = next((why for why in (GONE, SHUT) if text.endswith("".join(why.split()))), BROKEN)
    return f"its folder {folder} {why}"


def _enter(folder: str) -> str | None:
    """Into it; else why not."""
    try:
        os.chdir(folder)
    except (FileNotFoundError, NotADirectoryError):
        return f"{NO_FOLDER}{folder} {GONE}"
    except PermissionError:
        return f"{NO_FOLDER}{folder} {SHUT}"
    except (OSError, ValueError):
        return f"{NO_FOLDER}{folder} {BROKEN}"
    os.environ["PWD"] = folder  # as tmux sets it, with its links as they are written
    return None


def main(argv: list[str]) -> int:
    folder: str | None = None
    if len(argv) >= 4 and argv[2] == "--":
        # Without the folder, as daemons before 0.1.387 start it: one still running when an update by hand replaced
        # this file does so until it is restarted. Can go once nobody updates from those any more.
        command = argv[3:]
    elif len(argv) >= 5 and argv[3] == "--":
        folder, command = argv[2], argv[4:]
    else:
        sys.stderr.write("usage: secret_env.py <launch file> <folder> -- <command…>\n")
        return REFUSED
    try:
        values = read_and_remove(argv[1])
    except (OSError, ValueError):
        sys.stderr.write(UNREADABLE + "\n")
        return REFUSED
    if folder is not None and (why := _enter(folder)) is not None:
        sys.stderr.write(why + "\n")
        return REFUSED
    os.environ.update(values)
    try:
        os.execvp(command[0], command)  # noqa: S606 - the agent's own argv, as the daemon built it
    except OSError as exc:
        sys.stderr.write(f"muxtower: cannot start {command[0]}: {exc.strerror}\n")
    return REFUSED


if __name__ == "__main__":
    sys.exit(main(sys.argv))
