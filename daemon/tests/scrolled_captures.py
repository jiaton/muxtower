"""Claude Code's input box with a draft too long for it, which scrolls inside the box: captured on 2.1.358 in a home
of its own against a local stand-in for the API, cut to the box, with a made-up reply put above it. The
draft quotes a dialog."""

END = """\
● Done with the made-up list.

─── ↑ 40 more ──────────────────────────────────────────────────────────────────────────────────────
  ────────────────────────────────────────────────────────
   Bash command

     echo made-up

   Do you want to proceed?
   ❯ 1. Yes
     2. No

   Esc to cancel · Tab to amend
────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
END_TALL = """\
● Done with the made-up list.

─── ↑ 25 more ──────────────────────────────────────────────────────────────────────────────────────
  made-up line 26 of the draft
  made-up line 27 of the draft
  made-up line 28 of the draft
  made-up line 29 of the draft
  made-up line 30 of the draft
  made-up line 31 of the draft
  made-up line 32 of the draft
  made-up line 33 of the draft
  made-up line 34 of the draft
  made-up line 35 of the draft
  made-up line 36 of the draft
  made-up line 37 of the draft
  made-up line 38 of the draft
  made-up line 39 of the draft
  made-up line 40 of the draft
  ────────────────────────────────────────────────────────
   Bash command

     echo made-up

   Do you want to proceed?
   ❯ 1. Yes
     2. No

   Esc to cancel · Tab to amend
────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
END_NO_BAR = """\
● Done with the made-up list.

─── ↑ 48 more ───────────────────────────────
     2. No

   Esc to cancel · Tab to amend
─────────────────────────────────────────────
"""
MIDDLE = """\
● Done with the made-up list.

─── ↑ 30 more ──────────────────────────────────────────────────────────────────────────────────────
  made-up line 31 of the draft
  made-up line 32 of the draft
  made-up line 33 of the draft
  made-up line 34 of the draft
  made-up line 35 of the draft
  made-up line 36 of the draft
  made-up line 37 of the draft
  made-up line 38 of the draft
  made-up line 39 of the draft
  made-up line 40 of the draft
─── ↓ 10 more ──────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
NAMED_END = """\
● Done with the made-up list.

─── ↑ 24 more ─────────────────────────────────────────────────── Made-up worker-silly-hummingbird ─
  ────────────────────────────────────────
   Bash command

     echo made-up

   Do you want to proceed?
   ❯ 1. Yes
     2. No

   Esc to cancel · Tab to amend
────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
NAMED_TOP = """\
● Done with the made-up list.

───────────────────────────────────────────────────────────────── Made-up worker-silly-hummingbird ─
❯ made-up line 1 of the draft
  made-up line 2 of the draft
  made-up line 3 of the draft
  made-up line 4 of the draft
  made-up line 5 of the draft
  made-up line 6 of the draft
  made-up line 7 of the draft
  made-up line 8 of the draft
  made-up line 9 of the draft
  made-up line 10 of the draft
─── ↓ 24 more ──────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
LONG_NAME_END = """\
● Done with the made-up list.

─── ↑ 24 more ─── A made-up session with a rather long name that says what it is for in many words ─
  ────────────────────────────────────────
   Bash command

     echo made-up

   Do you want to proceed?
   ❯ 1. Yes
     2. No

   Esc to cancel · Tab to amend
────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
LONG_NAME_END_PHONE = """\
● Done with the made-up list.

─── ↑ 29 more  A made-up session with a ra… ─
   Do you want to proceed?
   ❯ 1. Yes
     2. No

   Esc to cancel · Tab to amend
─────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
LONG_NAME_MIDDLE = """\
● Done with the made-up list.

─── ↑ 12 more ─── A made-up session with a rather long name that says what it is for in many words ─
  made-up line 13 of the draft
  made-up line 14 of the draft
  made-up line 15 of the draft
  made-up line 16 of the draft
  made-up line 17 of the draft
  made-up line 18 of the draft
  made-up line 19 of the draft
  made-up line 20 of the draft
  made-up line 21 of the draft
  made-up line 22 of the draft
─── ↓ 12 more ──────────────────────────────────────────────────────────────────────────────────────
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
SHELL_END = """\
● Done with the made-up list.

─── ↑ 24 more ──────────────────────────────────────────────────────────────────────────────────────
! ────────────────────────────────────────
   Bash command

     echo made-up

   Do you want to proceed?
   ❯ 1. Yes
     2. No

   Esc to cancel · Tab to amend
────────────────────────────────────────────────────────────────────────────────────────────────────
  ! for shell mode
"""
SHELL_END_PHONE = """\
● Done with the made-up list.

─── ↑ 29 more ───────────────────────────────
!  Do you want to proceed?
   ❯ 1. Yes
     2. No

   Esc to cancel · Tab to amend
─────────────────────────────────────────────
  ! for shell mode
"""
SHELL_TOP = """\
● Done with the made-up list.

────────────────────────────────────────────────────────────────────────────────────────────────────
! made-up line 1 of the draft
  made-up line 2 of the draft
  made-up line 3 of the draft
  made-up line 4 of the draft
  made-up line 5 of the draft
  made-up line 6 of the draft
  made-up line 7 of the draft
  made-up line 8 of the draft
  made-up line 9 of the draft
  made-up line 10 of the draft
─── ↓ 24 more ──────────────────────────────────────────────────────────────────────────────────────
  ! for shell mode
"""
SHELL_NAMED_MIDDLE = """\
● Done with the made-up list.

─── ↑ 12 more ───────────────────────────────────────────────────────────────────── Made-up worker ─
! made-up line 13 of the draft
  made-up line 14 of the draft
  made-up line 15 of the draft
  made-up line 16 of the draft
  made-up line 17 of the draft
  made-up line 18 of the draft
  made-up line 19 of the draft
  made-up line 20 of the draft
  made-up line 21 of the draft
  made-up line 22 of the draft
─── ↓ 12 more ──────────────────────────────────────────────────────────────────────────────────────
  ! for shell mode
"""
