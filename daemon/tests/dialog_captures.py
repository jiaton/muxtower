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
ASK_YES = """\
❯ SCENE askyes



























────────────────────────────────────────────────────────────────────────────────────────────────────
  Ask · Publish

  Do you want to publish the made-up page?
  ❯ 1. Yes
       Publish it now
    2. No
       Keep it as a draft
    3. Type something else

  ↑/↓ to navigate · enter to select · esc to cancel
"""
ASK_YES_PHONE = """\
❯ SCENE askyes












─────────────────────────────────────────────
  Ask · Publish

  Do you want to publish the made-up page?
  ❯ 1. Yes
       Publish it now
    2. No
       Keep it as a draft
    3. Type something else

  enter to select · esc to cancel
"""
ASK_QUOTING = """\
❯ SCENE askquote





















────────────────────────────────────────────────────────────────────────────────────────────────────
  Ask · Pick

  │ The tool will ask:
  │
  │ Do you want to proceed?
  │ 1. Yes
  │ 2. No
  │
  │ Which made-up option?
  ❯ 1. Option A
       The first
    2. Option B
       The second
    3. Type something else

  ↑/↓ to navigate · enter to select · esc to cancel
"""
PLAN = """\
  ⎿  /plan to preview
▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
   Ready to code?
   Here is Claude's plan:

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   A made-up plan

   1. Step one
   2. Step two
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
























  ────────────────────────────────────────────────────────────────────────────────────────────────
   Would you like to proceed?

   ❯ 1. Yes, and use auto mode
     2. Yes, manually approve edits
     3. Tell Claude what to change
        shift+tab to approve with this feedback

   ctrl+g to edit in nano · ~/.claude/plans/made-up-plan.md · esc to cancel
"""
PLAN_PHONE = """\
  ⎿  /plan to preview
▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
   Ready to code?
   Here is Claude's plan:

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   A made-up plan

   1. Step one
   2. Step two
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌






















  ─────────────────────────────────────────
   Would you like to proceed?

   ❯ 1. Yes, and use auto mode
     2. Yes, manually approve edits
     3. Tell Claude what to change
        shift+tab to approve with this
        feedback

   ctrl+g to edit in nano · …-plan.md ·
   esc to cancel
"""
PLAN_QUOTING = """\
  ⎿  /plan to preview
▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
   Ready to code?
   Here is Claude's plan:

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   A made-up plan

   1. Step one

   The tool will ask:

   Do you want to proceed?
   1. Yes
   2. No
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌



















  ────────────────────────────────────────────────────────────────────────────────────────────────
   Would you like to proceed?

   ❯ 1. Yes, and use auto mode
     2. Yes, manually approve edits
     3. Tell Claude what to change
        shift+tab to approve with this feedback

   ctrl+g to edit in nano · ~/.claude/plans/made-up-plan.md · esc to cancel
"""
PLAN_QUOTING_PHONE = """\
  ⎿  /plan to preview
▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
   Ready to code?
   Here is Claude's plan:

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   A made-up plan

   1. Step one

   The tool will ask:

   Do you want to proceed?
   1. Yes
   2. No
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

















  ─────────────────────────────────────────
   Would you like to proceed?

   ❯ 1. Yes, and use auto mode
     2. Yes, manually approve edits
     3. Tell Claude what to change
        shift+tab to approve with this
        feedback

   ctrl+g to edit in nano · …-plan.md ·
   esc to cancel
"""
PLAN_QUOTING_FAR = """\
  ⎿  /plan to preview
▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
   Ready to code?
   Here is Claude's plan:

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   A made-up plan

   The tool will ask:

   Do you want to proceed?
   1. Yes
   2. No

   - Then step 1
   - Then step 2
   - Then step 3
   - Then step 4
   - Then step 5
   - Then step 6
   - Then step 7
   - Then step 8
   - Then step 9
   - Then step 10
   - Then step 11
   - Then step 12
   - Then step 13
   - Then step 14
   - Then step 15
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌





  ────────────────────────────────────────────────────────────────────────────────────────────────
   Would you like to proceed?

   ❯ 1. Yes, and use auto mode
     2. Yes, manually approve edits
     3. Tell Claude what to change
        shift+tab to approve with this feedback

   ctrl+g to edit in nano · ~/.claude/plans/made-up-plan.md · esc to cancel
"""
EDIT = """\
● Update(made.txt)




















────────────────────────────────────────────────────────────────────────────────────────────────────
 Edit file
 made.txt

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 1 -one
 1 +two
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to make this edit to made.txt?
 ❯ 1. Yes
   2. Yes, and switch to accept edits (auto-approve file edits and common file commands) for this
      session (shift+tab)
   3. No

 tab to amend · esc to cancel
"""
EDIT_PHONE = """\
● Update(made.txt)


















─────────────────────────────────────────────
 Edit file
 made.txt

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 1 -one
 1 +two
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to make this edit to made.txt?
 ❯ 1. Yes
   2. Yes, and switch to accept edits
      (auto-approve file edits and common
      file commands) for this session
      (shift+tab)
   3. No

 tab to amend · esc to cancel
"""
FETCH = """\
● Fetch(https://example.com/)





















────────────────────────────────────────────────────────────────────────────────────────────────────
 Fetch
 Claude wants to fetch content from example.com

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 url: https://example.com/
 prompt: What is it?
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to allow Claude to fetch this content?
 ❯ 1. Yes
   2. Yes, and don't ask again for example.com
   3. No, and tell Claude what to do differently

 enter to confirm · esc to cancel
"""
FETCH_PHONE = """\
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
"""
SEARCH = """\
● Web Search("a made-up query")
























────────────────────────────────────────────────────────────────────────────────────────────────────
 Tool use
 │ Claude wants to search the web for: a made-up query
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 Web Search("a made-up query")
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again for Web Search commands in ~/demo
   3. No

 tab to amend · esc to cancel
"""
SEARCH_PHONE = """\
● Web Search("a made-up query")





















─────────────────────────────────────────────
 Tool use
 │ Claude wants to search the web for: a
 │ made-up query
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 Web Search("a made-up query")
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 │ This tool: Web Search
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again for this tool
      in this project
   3. No

 tab to amend · esc to cancel
"""
MCP = """\
────────────────────────────────────────────────────────────────────────────────────────────────────
 Tool use
 madeup — Note Tool: (MCP)
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 text: "a made-up note"
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 About the madeup — Note Tool:
 │ Keep a made-up note

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again for madeup — Note commands in ~/demo
   3. No

 tab to amend · esc to cancel
"""
MCP_PHONE = """\
─────────────────────────────────────────────
 Tool use
 madeup — Note Tool: (MCP)
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 text: "a made-up note"
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 About the madeup — Note Tool:
 │ Keep a made-up note

 │ This tool: madeup — Note
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again for this tool
      in this project
   3. No

 tab to amend · esc to cancel
"""
# The first start of Claude Code 2.1.357, before any input box: the theme, whose list shortens and scrolls in a short
# pane, then how to sign in.
THEME = """\
 Let's get started.

 Choose the text style that looks best with your terminal
 To change this later, run /theme

 ❯ ✔ Auto (match terminal)
     Dark mode
     Light mode
     Dark mode (colorblind-friendly)
     Light mode (colorblind-friendly)
     Dark mode (ANSI colors only)
     Light mode (ANSI colors only)

 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
  1  function greet() {
  2 -  console.log("Hello, World!");
  2 +  console.log("Hello, Claude!");
  3  }
 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 ↑/↓ to navigate · enter to continue · ctrl+t to disable highlighting
"""
THEME_PHONE = """\
 Let's get started.

 Choose the text style that looks best with
 your terminal
 To change this later, run /theme

 ❯ ✔ Auto (match terminal)
     Dark mode
     Light mode
     Dark mode (colorblind-friendly)
     Light mode (colorblind-friendly)
     Dark mode (ANSI colors only)
     Light mode (ANSI colors only)

 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
  1  function greet() {
  2 -  console.log("Hello, World!");
  2 +  console.log("Hello, Claude!");
  3  }
 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 enter to continue · ctrl+t to disable
 highlighting
"""
THEME_SHORT = """\
 Choose the text style that looks best with your terminal
 To change this later, run /theme

   ↑ 3 more
     Dark mode (colorblind-friendly)
     Light mode (colorblind-friendly)
 ❯   Dark mode (ANSI colors only)
     Light mode (ANSI colors only)

 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
  1  function greet() {
  2 -  console.log("Hello, World!");
  2 +  console.log("Hello, Claude!");
  3  }
 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 ↑/↓ to navigate · enter to continue · ctrl+t to disable highlighting
"""
THEME_13_HIGH = """\
 Choose the text style that looks best with your terminal
 To change this later, run /theme

 ❯   Dark mode

 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
  1  function greet() {
  2 -  console.log("Hello, World!");
  2 +  console.log("Hello, Claude!");
  3  }
 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 ↑/↓ to navigate · enter to continue · ctrl+t to disable highlighting
"""
THEME_13_HIGH_PHONE = """\
 To change this later, run /theme

 ❯ ✔ Auto (match terminal)

 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
  1  function greet() {
  2 -  console.log("Hello, World!");
  2 +  console.log("Hello, Claude!");
  3  }
 ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 enter to continue · ctrl+t to disable
 highlighting
"""
SIGN_IN = """\
Welcome to Claude Code v2.1.357

 Claude Code can be used with your Claude subscription or billed based on API usage through your
 Console account.

 Select login method:

 ❯ 1. Claude account with subscription · Individual, Team, or Enterprise
   2. Anthropic Console account · API usage billing
   3. 3rd-party platform · Bedrock, Microsoft Foundry, Google Vertex AI
"""
SIGN_IN_PHONE = """\
 Claude Code can be used with your Claude
 subscription or billed based on API usage
 through your Console account.

 Select login method:

 ❯ 1. Claude account with subscription ·
      Individual, Team, or Enterprise
   2. Anthropic Console account · API usage
      billing
   3. 3rd-party platform · Bedrock, Microsoft
      Foundry, Google Vertex AI
"""
