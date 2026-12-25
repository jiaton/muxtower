"""A made-up scrolled draft that quotes a dialog, in a pane made smaller from 100 columns and not drawn again yet, as
`tmux capture-pane -p -J` gives it: tmux 3.4's own, of a program that prints the draft once. Not Claude Code's. The
box's upper edge ("─── ↑ 40 more ───") is above what shows, and a line tmux wrapped is one line again, wider than the
pane. <the dialog of `screens.py`>_<rows of the pane>: 45 columns wide now. SHORTER_*: 3 rows less, as wide as before,
nothing wrapped. NARROWER_SHORTER_*: both. *_MORE_BELOW: more of the draft is below what shows, too."""

PERMISSION_30 = """\
─────
   Bash command

     rm -rf build/
     Remove the build directory

   Do you want to proceed?
   ❯ 1. Yes
     2. Yes, allow rm commands during this session
     3. No, and tell Claude what to do differently (esc)
────────────────────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

PERMISSION_60 = """\
─────
   Bash command

     rm -rf build/
     Remove the build directory

   Do you want to proceed?
   ❯ 1. Yes
     2. Yes, allow rm commands during this session
     3. No, and tell Claude what to do differently (esc)
────────────────────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

FETCH_PHONE_30 = """\



  ─────────────────────────────────────────────
   Fetch
   Claude wants to fetch content from
   example.com

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   url: https://example.com/
   prompt: What is it?
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

   Do you want to allow Claude to fetch this
   content?
   ❯ 1. Yes
     2. Yes, and don't ask again for
        example.com
     3. No, and tell Claude what to do
        differently

   enter to confirm · esc to cancel
────────────────────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

FETCH_PHONE_60 = """\
















  ─────────────────────────────────────────────
   Fetch
   Claude wants to fetch content from
   example.com

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   url: https://example.com/
   prompt: What is it?
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

   Do you want to allow Claude to fetch this
   content?
   ❯ 1. Yes
     2. Yes, and don't ask again for
        example.com
     3. No, and tell Claude what to do
        differently

   enter to confirm · esc to cancel
────────────────────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

SHORTER_PERMISSION = """\
  words of mine
  words of mine
  words of mine
  ● Bash(rm -rf build/)
  ────────────────────────────────────────────────
   Bash command

     rm -rf build/
     Remove the build directory

   Do you want to proceed?
   ❯ 1. Yes
     2. Yes, allow rm commands during this session
     3. No, and tell Claude what to do differently (esc)
────────────────────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

NARROWER_SHORTER_PERMISSION = """\
     rm -rf build/
     Remove the build directory

   Do you want to proceed?
   ❯ 1. Yes
     2. Yes, allow rm commands during this session
     3. No, and tell Claude what to do differently (esc)
────────────────────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

SHORTER_PERMISSION_MORE_BELOW = """\
  words of mine
  words of mine
  words of mine
  ● Bash(rm -rf build/)
  ────────────────────────────────────────────────
   Bash command

     rm -rf build/
     Remove the build directory

   Do you want to proceed?
   ❯ 1. Yes
     2. Yes, allow rm commands during this session
     3. No, and tell Claude what to do differently (esc)
─── ↓ 7 more ───────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

NARROWER_SHORTER_PERMISSION_MORE_BELOW = """\
     rm -rf build/
     Remove the build directory

   Do you want to proceed?
   ❯ 1. Yes
     2. Yes, allow rm commands during this session
     3. No, and tell Claude what to do differently (esc)
─── ↓ 7 more ───────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

SHORTER_FETCH_PHONE = """\
  words of mine
  words of mine
  words of mine
  ● Fetch(https://example.com/)

















  ─────────────────────────────────────────────
   Fetch
   Claude wants to fetch content from
   example.com

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   url: https://example.com/
   prompt: What is it?
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

   Do you want to allow Claude to fetch this
   content?
   ❯ 1. Yes
     2. Yes, and don't ask again for
        example.com
     3. No, and tell Claude what to do
        differently

   enter to confirm · esc to cancel
────────────────────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

NARROWER_SHORTER_FETCH_PHONE = """\













  ─────────────────────────────────────────────
   Fetch
   Claude wants to fetch content from
   example.com

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   url: https://example.com/
   prompt: What is it?
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

   Do you want to allow Claude to fetch this
   content?
   ❯ 1. Yes
     2. Yes, and don't ask again for
        example.com
     3. No, and tell Claude what to do
        differently

   enter to confirm · esc to cancel
────────────────────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

SHORTER_FETCH_PHONE_MORE_BELOW = """\
  words of mine
  words of mine
  words of mine
  ● Fetch(https://example.com/)

















  ─────────────────────────────────────────────
   Fetch
   Claude wants to fetch content from
   example.com

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   url: https://example.com/
   prompt: What is it?
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

   Do you want to allow Claude to fetch this
   content?
   ❯ 1. Yes
     2. Yes, and don't ask again for
        example.com
     3. No, and tell Claude what to do
        differently

   enter to confirm · esc to cancel
─── ↓ 7 more ───────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""

NARROWER_SHORTER_FETCH_PHONE_MORE_BELOW = """\













  ─────────────────────────────────────────────
   Fetch
   Claude wants to fetch content from
   example.com

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   url: https://example.com/
   prompt: What is it?
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

   Do you want to allow Claude to fetch this
   content?
   ❯ 1. Yes
     2. Yes, and don't ask again for
        example.com
     3. No, and tell Claude what to do
        differently

   enter to confirm · esc to cancel
─── ↓ 7 more ───────────────────────────────────────────────────────────────────────────────────────
  ? for shortcuts
"""
