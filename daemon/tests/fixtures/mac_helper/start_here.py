"""Stands for scripts/mac-helper/start.py where there is no macOS: the same arguments and the same answer."""

import subprocess
import sys

NULL = subprocess.DEVNULL
try:
    print(subprocess.Popen(sys.argv[1:], stdin=NULL, stdout=NULL, stderr=NULL, start_new_session=True).pid)  # noqa: S603
except OSError as exc:
    sys.exit(str(exc))
