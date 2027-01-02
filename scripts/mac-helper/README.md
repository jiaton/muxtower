# muxtower helper for macOS

A small app that starts one tmux server and stays its parent. macOS asks about, and remembers, the app a program runs
under: with the helper that is "muxtower helper". Nothing in muxtower starts it yet.

- `daemon/src/muxtower/mac_helper/helper.c`: the program. Two arguments, the absolute path of tmux and a socket's name
  (letters, digits, `_`, `-`, at most 48); anything else exits 2. It runs `tmux -D -L <name>`, passes SIGTERM, SIGINT
  and SIGHUP on, and ends with tmux, with its code (128 and the signal's number when a signal ended it; 1 when tmux
  could not be started). It checks nothing else: who starts it does.
- `Info.plist` beside it: its name, and the sentence macOS shows with its question.
- `bundle.py` beside it: what the built zip holds, to the byte.
- `build.sh`: builds the app twice and fails unless both are equal. Xcode 16.4, both processors, macOS 11 or later,
  signed ad hoc. `package.py` makes the zip, the same for the same app.
- `start.py`: starts the helper as its own responsible process, in a session of its own, with no file of the caller's.
- `prove.py`: tries the built app with a tmux of its own.

`.github/workflows/mac-helper.yml`, started by hand, builds it and tries it on both kinds of Mac. The zip, a
test build, is kept there for a day; nothing is published or committed by it.

**Once built, it does not change.** macOS knows the app by its bytes: with other bytes it may ask again. So
the zip goes beside `bundle.py`, its digests into `bundle.HELPER` and into `daemon/tests/test_mac_helper.py`, which also
has those of `helper.c` and `Info.plist`.

Whoever runs programs as the same user can use the access given to the helper, as with a terminal that has it.
