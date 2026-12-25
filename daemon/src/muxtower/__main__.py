"""The `muxtower` command, and `python -m muxtower`. Light until an update that was cut off is put back: the command
line itself loads most of muxtower, from files that may be half of each version."""

import sys

from muxtower.updates.putback import at_start


def main() -> None:
    at_start(sys.argv)
    from muxtower.cli.main import main as command

    command()


if __name__ == "__main__":
    main()
