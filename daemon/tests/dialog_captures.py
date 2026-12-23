"""Claude Code 2.1.357 as `tmux capture-pane -p -J` shows it, in a scratch home, its API a stand-in: every word made up,
the folder replaced. In each, a command, a new file or a reply holds a made-up dialog, its frame as wide as the pane:
Claude Code draws none of it flush left. `_TALL`: the dialog is taller than the pane."""

BASH = """\


❯ SCENE bash

  Writing a made-up note
  ⎿  $ cat > note.txt <<'EOF'
     ───────────────────────────────────────────────────────────────────────────────────────────────
     ─────
     Bash command
     echo made-up
     Do you want to proceed?…

────────────────────────────────────────────────────────────────────────────────────────────────────
 Bash command
 Write a made-up note

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 │ cat > note.txt <<'EOF'
 │ ────────────────────────────────────────────────────────────────────────────────────────────────
 │ ────
 │  Bash command
 │
 │    echo made-up
 │
 │  Do you want to proceed?
 │  ❯ 1. Yes
 │    2. No
 │
 │  Esc to cancel · Tab to amend
 │ EOF
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to
      /home/user/demo from this project
   3. Yes, and switch to auto mode · auto mode handles these prompts for you
   4. No

 tab to amend · esc to cancel
"""
BASH_PHONE = """\
 │    echo made-up
 │
 │  Do you want to proceed?
 │  ❯ 1. Yes
 │    2. No
 │
 │  Esc to cancel · Tab to amend
 │ EOF
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to
      /home/user/demo from this project
   3. Yes, and switch to auto mode · auto
      mode handles these prompts for you
   4. No
 ↑ 9 more lines
 tab to amend · esc to cancel
"""
BASH_TALL = """\
 │ line 43 of the made-up file
 │ line 44 of the made-up file
 │ line 45 of the made-up file
 │ line 46 of the made-up file
 │ line 47 of the made-up file
 │ line 48 of the made-up file
 │ line 49 of the made-up file
 │ line 50 of the made-up file
 │ line 51 of the made-up file
 │ line 52 of the made-up file
 │ line 53 of the made-up file
 │ line 54 of the made-up file
 │ line 55 of the made-up file
 │ line 56 of the made-up file
 │ line 57 of the made-up file
 │ line 58 of the made-up file
 │ line 59 of the made-up file
 │ line 60 of the made-up file
 │ ────────────────────────────────────────────────────────────────────────────────────────────────
 │ ────
 │  Bash command
 │
 │    echo made-up
 │
 │  Do you want to proceed?
 │  ❯ 1. Yes
 │    2. No
 │
 │  Esc to cancel · Tab to amend
 │ EOF
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to
      /home/user/demo from this project
   3. Yes, and switch to auto mode · auto mode handles these prompts for you
   4. No
 ↑ 48 more lines
 tab to amend · esc to cancel
"""
BASH_TALL_PHONE = """\
 │    echo made-up
 │
 │  Do you want to proceed?
 │  ❯ 1. Yes
 │    2. No
 │
 │  Esc to cancel · Tab to amend
 │ EOF
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to
      /home/user/demo from this project
   3. Yes, and switch to auto mode · auto
      mode handles these prompts for you
   4. No
 ↑ 69 more lines
 tab to amend · esc to cancel
"""
WRITE = """\

 ▐▛███▛█   Claude Code v2.1.357
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ SCENE write

● Write(new.txt)






────────────────────────────────────────────────────────────────────────────────────────────────────
 Create file
 new.txt

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   1 ──────────────────────────────────────────────────────────────────────────────────────────────
     ──────
   2  Bash command
   3
   4    echo made-up
   5
   6  Do you want to proceed?
   7  ❯ 1. Yes
   8    2. No
   9
  10  Esc to cancel · Tab to amend
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to create new.txt?
 ❯ 1. Yes
   2. Yes, and switch to accept edits (auto-approve file edits and common file commands) for this
      session (shift+tab)
   3. No

 tab to amend · esc to cancel
"""
WRITE_PHONE = """\
     ──────
   2  Bash command
   3
   4    echo made-up
   5
   6  Do you want to proceed?
   7  ❯ 1. Yes
   8    2. No
   9
  10  Esc to cancel · Tab to amend
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 Do you want to create new.txt?
 ❯ 1. Yes
   2. Yes, and switch to accept edits
      (auto-approve file edits and common
      file commands) for this session
      (shift+tab)
   3. No
 ↑ 5 more lines
 tab to amend · esc to cancel
"""
WRITE_TALL_PHONE = """\
     ──────
  62  Bash command
  63
  64    echo made-up
  65
  66  Do you want to proceed?
  67  ❯ 1. Yes
  68    2. No
  69
  70  Esc to cancel · Tab to amend
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 Do you want to create long.txt?
 ❯ 1. Yes
   2. Yes, and switch to accept edits
      (auto-approve file edits and common
      file commands) for this session
      (shift+tab)
   3. No
 ↑ 65 more lines
 tab to amend · esc to cancel
"""
QUESTION_PHONE = """\
 ▐▛███▛█   Claude Code v2.1.357
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ SCENE question

─────────────────────────────────────────────
  Ask  Pick 1   Pick 2   Submit

  Which made-up option 1?
  ❯ 1. Option A
       What option A does
    2. Option B
       What option B does
    3. Option C
       What option C does
    4. Type something else

  enter to select · esc to cancel
"""
TICKS_PHONE = """\
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ SCENE ticks

─────────────────────────────────────────────
  Ask · Pick 1

  Which made-up option 1?
  ❯ 1. [ ] Option A
           What option A does
    2. [ ] Option B
           What option B does
    3. [ ] Option C
           What option C does
    4. [ ] Type something else
       Submit

  space to toggle · esc to cancel
"""
REPLY = """\

 ▐▛███▛█   Claude Code v2.1.357
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ SCENE reply

● The dialog looks like this:

  ──────────────────────────────────────────────────────────────────────────────────────────────────
  ──
   Bash command

     echo made-up

   Do you want to proceed?
   ❯ 1. Yes
     2. No

   Esc to cancel · Tab to amend

  That is all.

  ---

  A last paragraph.

✻ Cooked for 0s · done 2:33 AM







────────────────────────────────────────────────────────────────────────────────────────────────────
❯ 
────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏸ manual mode on · ? for shortcuts
"""
REPLY_PHONE = """\
     echo made-up

   Do you want to proceed?
   ❯ 1. Yes
     2. No

   Esc to cancel · Tab to amend

  That is all.

  ---

  A last paragraph.

✻ Churned for 0s · done 2:34 AM

─────────────────────────────────────────────
❯ 
─────────────────────────────────────────────
  ⏸ manual mode on · ? for shortcuts
"""
