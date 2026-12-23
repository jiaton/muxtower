#!/usr/bin/env python3
"""What a new version of an agent draws that its runtime file does not know yet, from the daemon's log: run it a while
after updating the agent. Read-only.

  python3 scripts/hint-watch.py [LOG]     (default: daemon.log in muxtower's state folder)
  journalctl --user -u muxtower | python3 scripts/hint-watch.py -     (Linux, where the service logs to the journal)

Prints each distinct warning once: how many times it was logged, the first and the last time, and what it says. A new
hint in a dialog's footer (`[interaction] hints` could name it), or a list whose choices are not offered for a line
under it (`under_choices` could). The daemon says each once a run, so a count is of runs, not of dialogs.
`--self-test` checks the script."""

import os
import re
import sys
from collections.abc import Iterable
from pathlib import Path

HINT = "a hint not known yet in a footer: "
NO_CHOICES = "no choices, for a line under them: "
SAID_BY = Path(__file__).resolve().parents[1] / "daemon/src/muxtower/runtimes/spec.py"
# As `muxtower serve` writes a line, after whatever the journal puts before it.
LINE = re.compile(
    r"(?:^|\s)(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)(?:,\d+)? muxtower\.\S+ WARNING "
    rf"(runtime [^:]+: (?:{re.escape(HINT)}|rule .+?: {re.escape(NO_CHOICES)}).*)"
)


def report(lines: Iterable[str]) -> list[str]:
    """Each distinct warning, in the order first met, with its count, its first and its last time."""
    found: dict[str, tuple[int, str, str]] = {}
    read = 0
    for read, line in enumerate(lines, 1):
        if match := LINE.search(line):
            at, said = match[1], "".join(c for c in match[2] if c.isprintable()).strip()
            count, first, last = found.get(said, (0, at, at))
            found[said] = (count + 1, min(first, at), max(last, at))
    if not found:  # with how much was read: an empty log says nothing either way
        return [f"no such warning in {read} lines"]
    return [f"{count}x  {first} .. {last}  {said}" for said, (count, first, last) in found.items()]


def default_log() -> Path:
    if state := os.environ.get("MUXTOWER_STATE_DIR"):
        return Path(state).expanduser() / "daemon.log"
    return Path(os.environ.get("XDG_STATE_HOME") or "~/.local/state").expanduser() / "muxtower" / "daemon.log"


def self_test() -> None:
    hint = f"runtime sample-agent: {HINT}ctrl+y to share the plan"
    under = f"runtime sample-agent: rule permission-box: {NO_CHOICES}Tip: press … twice"
    log = [
        f"2026-03-02 09:00:00,120 muxtower.runtimes WARNING {hint}\n",
        "2026-03-02 09:00:01,000 muxtower.sessions INFO session 0a1b2c3d4e5f: started\n",
        f"Mar 03 10:00:00 build-box muxtower[42]: 2026-03-03 10:00:00,001 muxtower.runtimes WARNING {under}\n",
        f"2026-03-04 11:00:00,500 muxtower.runtimes WARNING {hint}\n",
        f"2026-03-01 08:00:00,000 muxtower.runtimes WARNING {hint}\n",  # an older log after a newer one
        f"2026-03-05 12:00:00,000 muxtower.runtimes INFO {hint}\n",  # not the warning
        f"2026-03-05 12:00:01,000 muxtower.sessions WARNING session 0a1b2c3d4e5f: its name is {hint}\n",  # quoted
        "2026-03-05 12:00:02,000 muxtower.runtimes WARNING runtime sample-agent: ignoring [stop]\n",
    ]
    assert report(log) == [
        f"3x  2026-03-01 08:00:00 .. 2026-03-04 11:00:00  {hint}",
        f"1x  2026-03-03 10:00:00 .. 2026-03-03 10:00:00  {under}",
    ], report(log)
    assert report([]) == ["no such warning in 0 lines"] and report(log[1:2]) == ["no such warning in 1 lines"]
    assert "\x1b" not in report([f"2026-03-02 09:00:00,1 muxtower.runtimes WARNING {hint}\x1b[2J\n"])[0]
    source = SAID_BY.read_text(encoding="utf-8")  # reworded there, this would find nothing and say all is well
    for said in (f'"runtime %s: {HINT}', f'"runtime %s: rule %s: {NO_CHOICES}'):
        assert said in source, f"{SAID_BY.name} no longer logs {said!r}: change it here too"


def main(argv: list[str]) -> int:
    if argv == ["--self-test"]:
        self_test()
        print("hint-watch.py: self-test passed")
        return 0
    if len(argv) > 1 or (argv and argv[0].startswith("-") and argv[0] != "-"):
        print(__doc__, file=sys.stderr)
        return 0 if argv in (["-h"], ["--help"]) else 2
    if argv == ["-"]:
        sys.stdin.reconfigure(errors="replace")  # type: ignore[union-attr]
        print(*report(sys.stdin), sep="\n")
        return 0
    log = Path(argv[0]) if argv else default_log()
    try:
        with log.open(encoding="utf-8", errors="replace") as lines:
            print(*report(lines), sep="\n")
    except OSError as exc:
        print(f"cannot read {log}: {exc.strerror}. On Linux the service logs to the journal:", file=sys.stderr)
        print("  journalctl --user -u muxtower | python3 scripts/hint-watch.py -", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
