"""Codex 0.177.3's dialogs as it draws them, from the owner's message on where it shows. <dialog>_<columns>X<rows>: the
size of the pane each was captured in. Words made up, folders replaced. NOTES_*: a question with its notes open.
TWO_*, LAST_*: the first and the last of two questions, LAST_NOTES_*: with notes.
UPGRADE_*: offered at start-up, over nothing. REPLY_*: a reply that quotes a whole dialog, with the box under it.
DRAFT_*: a draft that does."""

COMMAND_100X45 = """\
› Make a made-up file


• Running touch made-up.txt


  Would you like to run the following command?

  Environment: local

  Reason: Do you want to allow a made-up file to be written?

  $ touch made-up.txt


› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `touch made-up.txt` (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""
COMMAND_45X45 = """\
› Make a made-up file


• Running touch made-up.txt


  Would you like to run the following
  command?

  Environment: local

  Reason: Do you want to allow a made-up
  file to be written?

  $ touch made-up.txt


› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands
     that start with `touch made-up.txt` (p)
  3. No, and tell Codex what to do
     differently (esc)

  Press enter to confirm or esc to cancel
"""
COMMAND_100X13 = """\
  Would you like to run the following command?

  Environment: local

  Reason: Do you want to allow a made-up file to be written?

  $ touch made-up.txt
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `touch made-up.txt` (p)
  3. No, and tell Codex what to do differently (esc)
  Press enter to confirm or esc to cancel
"""
COMMAND_45X13 = """\
  Would you like to run the following
  command?

  Environment: local

  Reason: Do you want to allow a made-up
  [… 9 lines] ^a view all
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands
     that start with `touch made-up.txt` (p)
  Press enter to confirm or esc to cancel
"""
LONG_COMMAND_100X45 = """\
› Write the made-up notes


• Running printf 'a made-up line that is long enough to wrap in a narrow pane\\n' > made-up-notes.txt
  │ && touch other.txt


  Would you like to run the following command?

  Environment: local

  Reason: Do you want to allow a made-up file to be written?

  $ printf 'a made-up line that is long enough to wrap in a narrow pane\\n' > made-up-notes.txt &&
  touch other.txt


› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `printf 'a made-up line that is long
     enough to wrap in a narrow pane\\n' > made-up-notes.txt && touch other.txt` (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""
LONG_COMMAND_45X45 = """\
› Write the made-up notes


• Running printf 'a made-up line that is long
  │ enough to wrap in a narrow pane\\n'
  │ > made-up-notes.txt && touch
  │ … +1 line


  Would you like to run the following
  command?

  Environment: local

  Reason: Do you want to allow a made-up
  file to be written?

  $ printf 'a made-up line that is long
  enough to wrap in a narrow pane\\n' >
  made-up-notes.txt && touch other.txt


› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands
     that start with `printf 'a made-up line
     that is long enough to wrap in a narrow
     pane\\n' > made-up-notes.txt && touch
     other.txt` (p)
  3. No, and tell Codex what to do
     differently (esc)

  Press enter to confirm or esc to cancel
"""
LONG_COMMAND_100X13 = """\
  Would you like to run the following command?

  Environment: local

  Reason: Do you want to allow a made-up file to be written?

  [… 8 lines] ^a view all
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `printf 'a made-up line that is long
     enough to wrap in a narrow pane\\n' > made-up-notes.txt && touch other.txt` (p)
  Press enter to confirm or esc to cancel
"""
LONG_COMMAND_45X13 = """\
  Would you like to run the following
  command?

  Environment: local

  Reason: Do you want to allow a made-up
  [… 11 lines] ^a view all
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands
     that start with `printf 'a made-up line
  Press enter to confirm or esc to cancel
"""
EDIT_100X45 = """\
› Change the made-up file


• Edited made.txt (+1 -1)
    1 -one
    1 +two


  Would you like to make the following edits?

  Description: Apply proposed file edits
  Destination: /home/user/demo/made.txt


› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""
EDIT_45X45 = """\
› Change the made-up file


• Edited made.txt (+1 -1)
    1 -one
    1 +two


  Would you like to make the following
  edits?

  Description: Apply proposed file edits
  Destination:
  /home/user/demo/made.txt


› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files
     (a)
  3. No, and tell Codex what to do
     differently (esc)

  Press enter to confirm or esc to cancel
"""
EDIT_100X13 = """\
  Would you like to make the following edits?

  Description: Apply proposed file edits
  Destination: /home/user/demo/made.txt


› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""
EDIT_45X13 = """\
  Would you like to make the following
  edits?

  Description: Apply proposed file edits
  Destination:
  /home/user/demo/made.txt
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files
     (a)
  Press enter to confirm or esc to cancel
"""
MCP_100X45 = """\
› Take a made-up note


• Calling madeup.note({"text":"a made-up note"})


  Field 1/1
  Allow the madeup MCP server to run tool "note"?

  text: a made-up note

  › 1. Allow   Run the tool and continue
    2. Cancel  Cancel this tool call
  enter to submit | esc to cancel
"""
MCP_45X45 = """\
› Take a made-up note


• Calling
  └ madeup.note({"text":"a made-up note"})


  Field 1/1
  Allow the madeup MCP server to run tool
  "note"?

  text: a made-up note

  › 1. Allow   Run the tool and continue
    2. Cancel  Cancel this tool call
  enter to submit | esc to cancel
"""
MCP_100X13 = """\
• Calling madeup.note({"text":"a made-up note"})


  Field 1/1
  Allow the madeup MCP server to run tool "note"?

  text: a made-up note

  › 1. Allow   Run the tool and continue
    2. Cancel  Cancel this tool call
  enter to submit | esc to cancel
"""
MCP_45X13 = """\
  Field 1/1
  Allow the madeup MCP server to run tool
  "note"?

  text: a made-up note

  › 1. Allow   Run the tool and continue
    2. Cancel  Cancel this tool call
  enter to submit | esc to cancel
"""
QUESTION_100X45 = """\
› Ask me which one



  Question 1/1 (1 unanswered)
  Which made-up option?

  › 1. Option A           The first
    2. No                 The second
    3. None of the above  Optionally, add details in notes (tab)

  tab to add notes | enter to submit answer | esc to interrupt
"""
QUESTION_45X45 = """\
› Ask me which one



  Question 1/1 (1 unanswered)
  Which made-up option?

  › 1. Option A           The first
    2. No                 The second
    3. None of the above  Optionally, add
                          details in notes
                          (tab)

  tab to add notes | enter to submit answer
  esc to interrupt
"""
QUESTION_100X13 = """\
› Ask me which one



  Question 1/1 (1 unanswered)
  Which made-up option?

  › 1. Option A           The first
    2. No                 The second
    3. None of the above  Optionally, add details in notes (tab)

  tab to add notes | enter to submit answer | esc to interrupt
"""
QUESTION_45X13 = """\
  Question 1/1 (1 unanswered)
  Which made-up option?

  › 1. Option A           The first
    2. No                 The second
    3. None of the above  Optionally, add
                          details in notes

  option 1/3 | tab to add notes
  enter to submit answer | esc to interrupt
"""
PLAN_100X45 = """\
› Plan the made-up work


• Proposed Plan


  # A made-up plan

  • Step one
  • Step two


  Worked for <1s • 09:28


  Implement this plan?


› 1. Yes, implement this plan          Switch to Default and start coding
  2. Yes, clear context and implement  Fresh thread with this plan
  3. No, stay in Plan mode             Continue planning with the model

  enter select · esc back
"""
PLAN_45X45 = """\
› Plan the made-up work


• Proposed Plan


  # A made-up plan

  • Step one
  • Step two


  Worked for <1s • 09:28


  Implement this plan?


› 1. Yes, implement this plan
  2. Yes, clear context and implement
  3. No, stay in Plan mode

  enter select · esc back
"""
PLAN_100X13 = """\
  Worked for <1s • 09:29


  Implement this plan?


› 1. Yes, implement this plan          Switch to Default and start coding
  2. Yes, clear context and implement  Fresh thread with this plan
  3. No, stay in Plan mode             Continue planning with the model

  enter select · esc back
"""
PLAN_45X13 = """\
  Worked for <1s • 09:29


  Implement this plan?


› 1. Yes, implement this plan
  2. Yes, clear context and implement
  3. No, stay in Plan mode

  enter select · esc back
"""
TRUST_100X45 = """\
  Folder access
  /home/user/demo

  Trust this folder? Codex can read, edit, and run files here, subject to your permission
  settings. Folder settings can run code automatically, even without a model request. Continue
  only if you trust these files. Your trust decision will be saved.

› 1. Trust and continue
  2. Back to Agent Command Center

  enter continue · esc back · ^c quit
"""
TRUST_45X45 = """\
  Folder access
  /home/user/demo

  Trust this folder? Codex can read, edit,
  and run files here, subject to your
  permission settings. Folder settings can
  run code automatically, even without a
  model request. Continue only if you trust
  these files. Your trust decision will be
  saved.

› 1. Trust and continue
  2. Back to Agent Command Center

  enter continue · esc back · ^c quit
"""
TRUST_100X13 = """\
  Folder access
  /home/user/demo

  Trust this folder? Codex can read, edit, and run files here, subject to your permission
  settings. Folder settings can run code automatically, even without a model request. Continue
  only if you trust these files. Your trust decision will be saved.

› 1. Trust and continue
  2. Back to Agent Command Center

  enter continue · esc back · ^c quit
"""
TRUST_45X13 = """\
  Folder access
  /home/user/demo
  Trust this folder? Codex can read, edit,
  and run files here, subject to your
  permission settings. Folder settings can
  run code automatically, even without a
  model request. Continue only if you trust
  these files. Your trust decision will be
  saved.
› 1. Trust and continue
  2. Back to Agent Command Center
  enter continue · esc back · ^c quit
"""
LONG_QUESTION_100X45 = """\
› Ask me the long one



  Question 1/1 (1 unanswered)
  Which made-up option should the made-up page use, given that it has many made-up parts, each
  with a made-up reason to be there, given that it has many made-up parts, each with a made-
  up reason to be there, given that it has many made-up parts, each with a made-up reason to be
  there, given that it has many made-up parts, each with a made-up reason to be there, given that
  it has many made-up parts, each with a made-up reason to be there, given that it has many made-
  up parts, each with a made-up reason to be there, given that it has many made-up parts, each
  with a made-up reason to be there, and that only one can be picked?

  › 1. Option A           The first
    2. No                 The second
    3. None of the above  Optionally, add details in notes (tab)

  tab to add notes | enter to submit answer | esc to interrupt
"""
LONG_QUESTION_100X13 = """\
  Question 1/1 (1 unanswered)
  Which made-up option should the made-up page use, given that it has many made-up parts, each
  with a made-up reason to be there, given that it has many made-up parts, each with a made-
  up reason to be there, given that it has many made-up parts, each with a made-up reason to be
  there, given that it has many made-up parts, each with a made-up reason to be there, given that
  it has many made-up parts, each with a made-up reason to be there, given that it has many made-
  up parts, each with a made-up reason to be there, given that it has many made-up parts, each
  with a made-up reason to be there, and that only one can be picked?
  › 1. Option A  The first
  option 1/3 | tab to add notes | enter to submit answer | esc to interrupt
"""
LONG_QUESTION_45X13 = """\
  Which made-up option should the made-up
  page use, given that it has many made-
  up parts, each with a made-up reason to
  be there, given that it has many made-
  up parts, each with a made-up reason to
  be there, given that it has many made-
  up parts, each with a made-up reason to
  be there, given that it has many made-
  up parts, each with a made-up reason to
  › 1. Option A  The first
"""
REPLY_COMMAND_100X45 = """\
› How does Codex ask?


• Codex asks like this:

  Would you like to run the following command?

  Environment: local

  Reason: Do you want to allow a made-up file to be written?

  $ touch made-up.txt


  › 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `touch made-up.txt` (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel

  Worked for <1s • 10:34

────────────────────────────────────────────────────────────────────────────────────────────────────
› Ask Codex to do anything
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo · How does Codex ask?
  ← for agents · ? for shortcuts
"""
REPLY_COMMAND_100X13 = """\
  › 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `touch made-up.txt` (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel

  Worked for <1s • 10:38

────────────────────────────────────────────────────────────────────────────────────────────────────
› Ask Codex to do anything
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo · How does Codex ask?
  ← for agents · ? for shortcuts
"""
REPLY_COMMAND_45X13 = """\
  that start with `touch made-up.txt` (p)
  3. No, and tell Codex what to do
  differently (esc)

  Press enter to confirm or esc to cancel

  Worked for <1s • 10:42

─────────────────────────────────────────────
› Ask Codex to do anything
─────────────────────────────────────────────
  made-up-model default · ~/demo · How …
  ← for agents
"""
REPLY_TOOL_100X45 = """\
› How does a tool ask?


• Codex asks like this:

  Field 1/1
  Allow the madeup MCP server to run tool "note"?

  text: a made-up note

  › 1. Allow   Run the tool and continue
    2. Cancel  Cancel this tool call
  enter to submit | esc to cancel

  Worked for <1s • 10:34

────────────────────────────────────────────────────────────────────────────────────────────────────
› Ask Codex to do anything
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo · How does a tool ask?
  ← for agents · ? for shortcuts
"""
REPLY_TOOL_100X13 = """\
  text: a made-up note

  › 1. Allow   Run the tool and continue
    2. Cancel  Cancel this tool call
  enter to submit | esc to cancel

  Worked for <1s • 10:38

────────────────────────────────────────────────────────────────────────────────────────────────────
› Ask Codex to do anything
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo · How does a tool ask?
  ← for agents · ? for shortcuts
"""
REPLY_TOOL_45X13 = """\
  text: a made-up note

  › 1. Allow   Run the tool and continue
    2. Cancel  Cancel this tool call
  enter to submit | esc to cancel

  Worked for <1s • 10:42

─────────────────────────────────────────────
› Ask Codex to do anything
─────────────────────────────────────────────
  made-up-model default · ~/demo · How …
  ← for agents
"""
DRAFT_100X45 = """\
────────────────────────────────────────────────────────────────────────────────────────────────────
› Would you like to run the following command?

  Environment: local

  Reason: Do you want to allow a made-up file to be written?

  $ touch made-up.txt


  › 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `touch made-up.txt` (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo
"""
DRAFT_100X13 = """\
────────────────────────────────────────────────────────────────────────────────────────────────────
› Reason: Do you want to allow a made-up file to be written?

  $ touch made-up.txt


  › 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `touch made-up.txt` (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
────────────────────────────────────────────────────────────────────────────────────────────────────
"""
DRAFT_45X13 = """\
─────────────────────────────────────────────
› $ touch made-up.txt


  › 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands
  that start with `touch made-up.txt` (p)
  3. No, and tell Codex what to do
  differently (esc)

  Press enter to confirm or esc to cancel
─────────────────────────────────────────────
"""
NOTES_100X45 = """\
› Ask me about the made-up menu



  Question 1/1 (1 unanswered)
  Which made-up option?

    1. Option A           The first
    2. No                 The second
  › 3. None of the above  Optionally, add details in notes (tab)
  ────────────────────────────────────────────────────────────────────────────────────────────────
  › fig jam
  ────────────────────────────────────────────────────────────────────────────────────────────────
  tab or esc to clear notes | enter to submit answer
"""
NOTES_45X45 = """\
› Ask me about the made-up menu



  Question 1/1 (1 unanswered)
  Which made-up option?

    1. Option A           The first
    2. No                 The second
  › 3. None of the above  Optionally, add
                          details in notes
                          (tab)
  ─────────────────────────────────────────
  › fig jam
  ─────────────────────────────────────────
  tab or esc to clear notes
  enter to submit answer
"""
UPGRADE_100X45 = """\
  Meet GPT-6 Sol

  Our latest Sol is more intelligent and more efficient so your usage limits go further. This
  model is a great daily driver for complex tasks, especially coding.

› 1. Try new model
  2. Use existing model

  enter/esc confirm · ^c quit
"""
UPGRADE_45X45 = """\
  Meet GPT-6 Sol

  Our latest Sol is more intelligent and
  more efficient so your usage limits go
  further. This model is a great daily
  driver for complex tasks, especially
  coding.

› 1. Try new model
  2. Use existing model

  enter/esc confirm · ^c quit
"""
UPGRADE_100X13 = """\
  Meet GPT-6 Sol

  Our latest Sol is more intelligent and more efficient so your usage limits go further. This
  model is a great daily driver for complex tasks, especially coding.

› 1. Try new model
  2. Use existing model

  enter/esc confirm · ^c quit
"""
UPGRADE_45X13 = """\
  Meet GPT-6 Sol

  Our latest Sol is more intelligent and
  more efficient so your usage limits go
  further. This model is a great daily
  driver for complex tasks, especially

› 1. Try new model
  2. Use existing model

  enter/esc confirm · ^c quit
"""
NOTES_100X13 = """\
  Question 1/1 (1 unanswered)
  Which made-up option?

    1. Option A           The first
    2. No                 The second
  › 3. None of the above  Optionally, add details in notes (tab)
  ────────────────────────────────────────────────────────────────────────────────────────────────
  › fig jam
  ────────────────────────────────────────────────────────────────────────────────────────────────
  tab or esc to clear notes | enter to submit answer
"""
NOTES_45X13 = """\
  Question 1/1 (1 unanswered)
  Which made-up option?

    1. Option A           The first
    2. No                 The second
  › 3. None of the above  Optionally, add
                          details in notes
                          (tab)
  tab or esc to clear notes
  enter to submit answer
"""
TWO_100X45 = """\
› Ask me two made-up things



  Question 1/2 (2 unanswered)
  Which made-up option?

  › 1. Option A           The first
    2. No                 The second
    3. None of the above  Optionally, add details in notes (tab)

  tab to add notes | enter to submit answer | ←/→ to navigate questions | esc to interrupt
"""
TWO_45X45 = """\
› Ask me two made-up things



  Question 1/2 (2 unanswered)
  Which made-up option?

  › 1. Option A           The first
    2. No                 The second
    3. None of the above  Optionally, add
                          details in notes
                          (tab)

  tab to add notes | enter to submit answer
  ←/→ to navigate questions
  esc to interrupt
"""
TWO_45X13 = """\
  Question 1/2 (2 unanswered)
  Which made-up option?

  › 1. Option A           The first
    2. No                 The second
    3. None of the above  Optionally, add

  option 1/3 | tab to add notes
  enter to submit answer
  ←/→ to navigate questions
"""
LAST_100X45 = """\
› Ask me two made-up things



  Question 2/2 (1 unanswered)
  Which made-up colour?

  › 1. Red                Warm
    2. Blue               Cold
    3. None of the above  Optionally, add details in notes (tab)

  tab to add notes | enter to submit all | ←/→ to navigate questions | esc to interrupt
"""
LAST_45X45 = """\
› Ask me two made-up things



  Question 2/2 (1 unanswered)
  Which made-up colour?

  › 1. Red                Warm
    2. Blue               Cold
    3. None of the above  Optionally, add
                          details in notes
                          (tab)

  tab to add notes | enter to submit all
  ←/→ to navigate questions
  esc to interrupt
"""
LAST_45X13 = """\
  Question 2/2 (1 unanswered)
  Which made-up colour?

  › 1. Red                Warm
    2. Blue               Cold
    3. None of the above  Optionally, add

  option 1/3 | tab to add notes
  enter to submit all
  ←/→ to navigate questions
"""
LAST_NOTES_100X45 = """\
› Ask me two made-up things



  Question 2/2 (1 unanswered)
  Which made-up colour?

  › 1. Red                Warm
    2. Blue               Cold
    3. None of the above  Optionally, add details in notes (tab)
  ────────────────────────────────────────────────────────────────────────────────────────────────
  › fig jam
  ────────────────────────────────────────────────────────────────────────────────────────────────
  tab or esc to clear notes | enter to submit all
"""
LAST_NOTES_45X45 = """\
› Ask me two made-up things



  Question 2/2 (1 unanswered)
  Which made-up colour?

  › 1. Red                Warm
    2. Blue               Cold
    3. None of the above  Optionally, add
                          details in notes
                          (tab)
  ─────────────────────────────────────────
  › fig jam
  ─────────────────────────────────────────
  tab or esc to clear notes
  enter to submit all
"""
LAST_NOTES_45X13 = """\
  Question 2/2 (1 unanswered)
  Which made-up colour?

  › 1. Red                Warm
    2. Blue               Cold
    3. None of the above  Optionally, add
                          details in notes
                          (tab)
  tab or esc to clear notes
  enter to submit all
"""
