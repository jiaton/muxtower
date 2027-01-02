"""start.py HELPER TMUX SOCKET: starts muxtower helper (the program in the app) in a session of its own, with no file of
ours open, as its own responsible process, prints its pid, and ends. macOS counts what a program does as its responsible
process's, which is else the one that started it.

Exit 0: started, its pid printed (not yet that its server is up). 3: macOS has no such call. 1: it could not be started.
After both nothing runs. 4: it was started, but its pid could not be printed.

Run by any Python 3.9 or later with `-I -S`: the standard library only."""

import ctypes
import os
import signal
import sys
from typing import Any

# <spawn.h> of macOS
SETSID, CLOEXEC_DEFAULT = 0x0400, 0x4000  # the second: no file but those of the file actions


def start(args: "list[str]", lib: Any) -> int:
    """The helper's pid. AttributeError, with nothing started, where the system has no such call."""
    disclaim = lib.responsibility_spawnattrs_setdisclaim
    attr, actions, pid = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_int()

    def must(error: int) -> None:
        if error:
            raise OSError(error, os.strerror(error))

    must(lib.posix_spawnattr_init(ctypes.byref(attr)))
    must(lib.posix_spawn_file_actions_init(ctypes.byref(actions)))
    must(lib.posix_spawnattr_setflags(ctypes.byref(attr), ctypes.c_short(SETSID | CLOEXEC_DEFAULT)))
    must(disclaim(ctypes.byref(attr), ctypes.c_int(1)))
    for fd in range(3):
        null = lib.posix_spawn_file_actions_addopen
        must(null(ctypes.byref(actions), ctypes.c_int(fd), b"/dev/null", ctypes.c_int(os.O_RDWR), ctypes.c_uint16(0)))
    argv = (ctypes.c_char_p * (len(args) + 1))(*map(os.fsencode, args), None)
    env = [k + b"=" + v for k, v in os.environb.items()]
    envp = (ctypes.c_char_p * (len(env) + 1))(*env, None)
    for ignored in (signal.SIGPIPE, signal.SIGXFSZ):  # Python ignores them, and the agents would inherit that
        signal.signal(ignored, signal.SIG_DFL)
    must(lib.posix_spawn(ctypes.byref(pid), argv[0], ctypes.byref(actions), ctypes.byref(attr), argv, envp))
    return pid.value


def main(args: "list[str]", lib: Any = None) -> int:
    try:
        pid = start(args, lib or ctypes.CDLL(None))
    except AttributeError:
        return 3
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 1
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)  # nobody reads it: an error like any other
    try:
        os.write(1, b"%d\n" % pid)
    except OSError:
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
