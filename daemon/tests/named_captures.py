"""Claude Code 2.1.357's dialogs as it draws them in a session with a name: the name closes the last rule on the screen,
under the dialog's footer. <dialog>_<columns>X<rows>: the size of the pane. Words and names made up, folders
replaced. NAME<n>_*: a permission in a session whose name is about n characters long."""

BASH_120X40 = """\
❯ Do the made-up thing

  Writing a made-up note
  ⎿  $ cat > note.txt <<'EOF'
     ───────────────────────────────────────────────────────────────────────────────────────────────────────────────────
     ─────
     Bash command
     echo made-up
     Do you want to proceed?…

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 Bash command
 Write a made-up note

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 │ cat > note.txt <<'EOF'
 │ ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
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
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to /home/user/demo from this project
   3. Yes, and switch to auto mode · auto mode handles these prompts for you
   4. No

 tab to amend · esc to cancel
──────────────────────────────────────────────────────────────────────────────────────────────── Made-up worker 2 bash ─
"""
BASH_45X45 = """\
❯ Do the made-up thing

  Writing a made-up note
  ⎿  $ cat > note.txt <<'EOF'
     ────────────────────────────────────────
     ─────
     Bash command
     echo made-up
     Do you want to proceed?…

─────────────────────────────────────────────
 Bash command
 Write a made-up note

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 │ cat > note.txt <<'EOF'
 │ ─────────────────────────────────────────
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
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to
      /home/user/demo from this
      project
   3. Yes, and switch to auto mode · auto
      mode handles these prompts for you
   4. No

 tab to amend · esc to cancel
───────────────────── Made-up worker 2 bash ─
"""
BASHPLAIN_120X40 = """\
❯ Do the made-up thing

  Making a made-up file
  ⎿  $ touch made-up.txt

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 Bash command
 Make a made-up file

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 touch made-up.txt
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to /home/user/demo from this project
   3. Yes, and switch to auto mode · auto mode handles these prompts for you
   4. No

 tab to amend · esc to cancel
─────────────────────────────────────────────────────────────────────────────────────────── Made-up worker 2 bashplain ─
"""
BASHPLAIN_45X45 = """\
❯ Do the made-up thing

  Making a made-up file
  ⎿  $ touch made-up.txt

─────────────────────────────────────────────
 Bash command
 Make a made-up file

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 touch made-up.txt
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to
      /home/user/demo from this
      project
   3. Yes, and switch to auto mode · auto
      mode handles these prompts for you
   4. No

 tab to amend · esc to cancel
──────────────── Made-up worker 2 bashplain ─
"""
BASHTALL_120X40 = """\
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
 │ ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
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
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to /home/user/demo from this project
   3. Yes, and switch to auto mode · auto mode handles these prompts for you
   4. No
 ↑ 48 more lines
 tab to amend · esc to cancel
──────────────────────────────────────────────────────────────────────────────────────────── Made-up worker 2 bashtall ─
"""
BASHTALL_45X45 = """\
 │ line 42 of the made-up file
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
 │ ─────────────────────────────────────────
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
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to
      /home/user/demo from this
      project
   3. Yes, and switch to auto mode · auto
      mode handles these prompts for you
   4. No
 ↑ 47 more lines
 tab to amend · esc to cancel
───────────────── Made-up worker 2 bashtall ─
"""
EDIT_120X40 = """\
❯ Do the made-up thing

● Update(made.txt)

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 Edit file
 made.txt

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 1 -one
 1 +two
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to make this edit to made.txt?
 ❯ 1. Yes
   2. Yes, and switch to accept edits (auto-approve file edits and common file commands) for this session (shift+tab)
   3. No

 tab to amend · esc to cancel
──────────────────────────────────────────────────────────────────────────────────────────────── Made-up worker 2 edit ─
"""
EDIT_45X45 = """\
❯ Do the made-up thing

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
───────────────────── Made-up worker 2 edit ─
"""
WRITE_120X40 = """\
❯ Do the made-up thing

● Write(new.txt)

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 Create file
 new.txt

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   1 ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────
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
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to create new.txt?
 ❯ 1. Yes
   2. Yes, and switch to accept edits (auto-approve file edits and common file commands) for this session (shift+tab)
   3. No

 tab to amend · esc to cancel
─────────────────────────────────────────────────────────────────────────────────────────────── Made-up worker 2 write ─
"""
WRITE_45X45 = """\
❯ Do the made-up thing

● Write(new.txt)

─────────────────────────────────────────────
 Create file
 new.txt

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   1 ───────────────────────────────────────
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

 tab to amend · esc to cancel
──────────────────── Made-up worker 2 write ─
"""
QUESTION_120X40 = """\
❯ Do the made-up thing

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
  Ask  Pick 1   Pick 2   Submit

  Which made-up option 1?
  ❯ 1. Option A
       What option A does
    2. Option B
       What option B does
    3. Option C
       What option C does
    4. Type something else

  ↑/↓ to navigate · ←/→ to switch · enter to select · esc to cancel
──────────────────────────────────────────────────────────────────────────────────────────── Made-up worker 2 question ─
"""
QUESTION_45X45 = """\
❯ Do the made-up thing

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
───────────────── Made-up worker 2 question ─
"""
PLAN_120X40 = """\

  ⎿  /plan to preview
▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
   Ready to code?
   Here is Claude's plan:

  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   A made-up plan

   1. Step one
   2. Step two
  ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

  ────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
   Would you like to proceed?

   ❯ 1. Yes, and use auto mode
     2. Yes, manually approve edits
     3. Tell Claude what to change
        shift+tab to approve with this feedback

   ctrl+g to edit in nano · ~/cfg/plans/scene-plan-smooth-fern.md · esc to cancel
──────────────────────────────────────────────────────────────────────────────────────────────── Made-up worker 2 plan ─
"""
PLAN_45X45 = """\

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

   ctrl+g to edit in nano · …-lobster.md ·
   esc to cancel
───────────────────── Made-up worker 2 plan ─
"""
FETCH_120X40 = """\
❯ Do the made-up thing

● Fetch(https://example.com/)

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 Fetch
 Claude wants to fetch content from example.com

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 url: https://example.com/
 prompt: What is it?
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to allow Claude to fetch this content?
 ❯ 1. Yes
   2. Yes, and don't ask again for example.com
   3. No, and tell Claude what to do differently

 enter to confirm · esc to cancel
─────────────────────────────────────────────────────────────────────────────────────────────── Made-up worker 2 fetch ─
"""
FETCH_45X45 = """\
❯ Do the made-up thing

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
──────────────────── Made-up worker 2 fetch ─
"""
MCP_120X40 = """\
❯ Do the made-up thing

● Calling madeup…

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 Tool use
 madeup — Note Tool: (MCP)
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 text: "a made-up note"
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 About the madeup — Note Tool:
 │ Keep a made-up note

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and don't ask again for madeup — Note commands in ~/demo
   3. No

 tab to amend · esc to cancel
───────────────────────────────────────────────────────────────────────────────────────────────── Made-up worker 2 mcp ─
"""
MCP_45X45 = """\
❯ Do the made-up thing

● Calling madeup…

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
────────────────────── Made-up worker 2 mcp ─
"""
NAME30_45X45 = """\
❯ Do the made-up thing

  Making a made-up file
  ⎿  $ touch made-up.txt

─────────────────────────────────────────────
 Bash command
 Make a made-up file

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 touch made-up.txt
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to
      /home/user/demo from this
      project
   3. Yes, and switch to auto mode · auto
      mode handles these prompts for you
   4. No

 tab to amend · esc to cancel
─────────── Made-up worker with thirty char ─
"""
NAME30_120X40 = """\
❯ Do the made-up thing

  Making a made-up file
  ⎿  $ touch made-up.txt

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 Bash command
 Make a made-up file

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 touch made-up.txt
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, and always allow access to /home/user/demo from this project
   3. Yes, and switch to auto mode · auto mode handles these prompts for you
   4. No

 tab to amend · esc to cancel
────────────────────────────────────────────────────────────────────────────────────── Made-up worker with thirty char ─
"""
NAME35_45X45 = """\
❯ Do the made-up thing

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
────── Made-up worker with 35 characters in ─
"""
NAME35_120X40 = """\
❯ Do the made-up thing

● Update(made.txt)

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 Edit file
 made.txt

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 1 -one
 1 +two
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to make this edit to made.txt?
 ❯ 1. Yes
   2. Yes, and switch to accept edits (auto-approve file edits and common file commands) for this session (shift+tab)
   3. No

 tab to amend · esc to cancel
───────────────────────────────────────────────────────────────────────────────── Made-up worker with 35 characters in ─
"""
NAME44_45X45 = """\
❯ Do the made-up thing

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
 Made-up worker with a name of forty-four … ─
"""
NAME44_120X40 = """\
❯ Do the made-up thing

● Fetch(https://example.com/)

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 Fetch
 Claude wants to fetch content from example.com

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
 url: https://example.com/
 prompt: What is it?
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to allow Claude to fetch this content?
 ❯ 1. Yes
   2. Yes, and don't ask again for example.com
   3. No, and tell Claude what to do differently

 enter to confirm · esc to cancel
───────────────────────────────────────────────────────────────────────── Made-up worker with a name of forty-four abc ─
"""
NAME70_45X45 = """\
❯ Do the made-up thing

● Write(new.txt)

─────────────────────────────────────────────
 Create file
 new.txt

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   1 ───────────────────────────────────────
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

 tab to amend · esc to cancel
 Made-up worker whose name goes on for far… ─
"""
NAME70_120X40 = """\
❯ Do the made-up thing

● Write(new.txt)

────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────
 Create file
 new.txt

╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
   1 ──────────────────────────────────────────────────────────────────────────────────────────────────────────────────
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
╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

 Do you want to create new.txt?
 ❯ 1. Yes
   2. Yes, and switch to accept edits (auto-approve file edits and common file commands) for this session (shift+tab)
   3. No

 tab to amend · esc to cancel
────────────────────────────────────────────── Made-up worker whose name goes on for far longer than any phone is wide ─
"""

# The last line of such dialogs at 45 columns: names of 38 to 43 letters, then long Chinese and emoji ones.
last_lines = [
    "──── Made-up worker with a name of abcdefgh ─",
    "─── Made-up worker with a name of abcdefghi ─",
    "── Made-up worker with a name of abcdefghij ─",
    "─ Made-up worker with a name of abcdefghijk ─",
    " Made-up worker with a name of abcdefghijkl ─",
    " Made-up worker with a name of abcdefghijk… ─",
    " a编造的工作会话名字很长很长很长很长很长很… ─",
    "─ ab编造的工作会话名字很长很长很长很长很长… ─",
    "── 编造的工作会话名字很长很长很长很长很长很 ─",
    "─ a编造的工作会话名字很长很长很长很长很长很 ─",
    "─ 🚀编造的工作会话名字很长很长很长很长很长… ─",
    " Made-up 🚀 worker 🚀 with 🚀 rockets 🚀 a… ─",
]
# A joined emoji measures wider than it is drawn.
last_line_joined = "────────────────────── 🛠️  Made-up 👩‍💻 worker ─"

# At its prompt with an empty input box, at 45 columns: names of 35 and 44 letters.
idle_35 = """\
❯ Do the made-up thing

● Done.

✻ Worked for 0s · done 2:45 PM





























                         ◐ medium · /effort
────── Made-up worker with 35 characters in ─
❯  
─────────────────────────────────────────────
  ⏸ manual mode on · ? for shortcuts · ← f…
"""
idle_44 = """\
❯ Do the made-up thing

● Done.

✻ Churned for 0s · done 2:45 PM





























                         ◐ medium · /effort
 Made-up worker with a name of forty-four … ─
❯  
─────────────────────────────────────────────
  ⏸ manual mode on · ? for shortcuts · ← f…
"""
