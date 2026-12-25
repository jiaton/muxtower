"""A made-up long Codex draft that quotes a dialog, in a pane made smaller from 100 columns and not drawn again yet, as
`tmux capture-pane -p -J` gives it: tmux 3.8a's own, of a program that prints the draft once. Not Codex's. The line the
draft opens with ("›") is above what shows, and a line tmux wrapped is one line again, wider than the pane.
SHORTER_<rows less>_*: as wide as before. NARROWER_*: 45 columns wide now. *_PLAIN_*: the box as older versions draw it,
*_RULED_*: between two rules, as 0.177.3 does. The status line shows in all of these. CUT_*, SAME_*: 5 rows less with
the cursor in the draft's last line: tmux takes rows from the bottom first, so the status line is gone, too."""

SHORTER_3_PLAIN_QUESTION = """\
    Question 1/1 (1 unanswered)
    Choose an option.

    › 1. Option 1  First choice.
      2. Option 2  Second choice.
      3. Option 3  Third choice.

    tab to add notes | enter to submit answer | esc to interrupt

  gpt-5.5 default · ~/projects/web
"""
SHORTER_3_PLAIN_PLAN = """\
    # Add a directory README

    ## Summary
    Create README.md with a brief overview of this directory and its text files.

    Worked for 1m 2s • 1:14 AM
    Implement this plan?
  › 1. Yes, implement this plan          Switch to Default and start coding
    2. Yes, clear context and implement  Start a fresh thread (current context: 2% used)
    3. No, stay in Plan mode             Continue planning with the model
    enter select · esc back

  gpt-5.5 default · ~/projects/web
"""
SHORTER_3_PLAIN_TRUST = """\
  > You are in /home/me/projects/web
    Do you trust the contents of this directory? Working with untrusted contents comes with higher
    risk of prompt injection. Trusting the directory allows project-local config, hooks, and exec
    policies to load.
  › 1. Yes, continue
    2. No, quit
    Press enter to continue

  gpt-5.5 default · ~/projects/web
"""
SHORTER_3_PLAIN_RATE_LIMIT = """\
    Approaching rate limits
    Switch to a model with lower credit usage?

  › 1. Switch to the smaller model
    2. Keep current model
    3. Keep current model (never show again)

  gpt-5.5 default · ~/projects/web
"""
SHORTER_3_PLAIN_TOOL = """\
    Field 1/1
    Allow the madeup MCP server to run tool "note"?

    text: a made-up note

    › 1. Allow   Run the tool and continue
      2. Cancel  Cancel this tool call
    enter to submit | esc to cancel

  gpt-5.5 default · ~/projects/web
"""
SHORTER_7_PLAIN_PLAN = """\

    Worked for 1m 2s • 1:14 AM
    Implement this plan?
  › 1. Yes, implement this plan          Switch to Default and start coding
    2. Yes, clear context and implement  Start a fresh thread (current context: 2% used)
    3. No, stay in Plan mode             Continue planning with the model
    enter select · esc back

  gpt-5.5 default · ~/projects/web
"""
SHORTER_7_PLAIN_TRUST = """\
  › 1. Yes, continue
    2. No, quit
    Press enter to continue

  gpt-5.5 default · ~/projects/web
"""
SHORTER_7_PLAIN_TOOL = """\

    › 1. Allow   Run the tool and continue
      2. Cancel  Cancel this tool call
    enter to submit | esc to cancel

  gpt-5.5 default · ~/projects/web
"""
NARROWER_PLAIN_QUESTION = """\
  made-up line 9
  made-up line 10
    Question 1/1 (1 unanswered)
    Choose an option.

    › 1. Option 1  First choice.
      2. Option 2  Second choice.
      3. Option 3  Third choice.

    tab to add notes | enter to submit answer | esc to interrupt

  gpt-5.5 default · ~/projects/web
"""
NARROWER_PLAIN_PLAN = """\

    ## Summary
    Create README.md with a brief overview of this directory and its text files.

    Worked for 1m 2s • 1:14 AM
    Implement this plan?
  › 1. Yes, implement this plan          Switch to Default and start coding
    2. Yes, clear context and implement  Start a fresh thread (current context: 2% used)
    3. No, stay in Plan mode             Continue planning with the model
    enter select · esc back

  gpt-5.5 default · ~/projects/web
"""
NARROWER_PLAIN_TRUST = """\
    Do you trust the contents of this directory? Working with untrusted contents comes with higher
    risk of prompt injection. Trusting the directory allows project-local config, hooks, and exec
    policies to load.
  › 1. Yes, continue
    2. No, quit
    Press enter to continue

  gpt-5.5 default · ~/projects/web
"""
NARROWER_PLAIN_RATE_LIMIT = """\
  made-up line 9
  made-up line 10
    Approaching rate limits
    Switch to a model with lower credit usage?

  › 1. Switch to the smaller model
    2. Keep current model
    3. Keep current model (never show again)

  gpt-5.5 default · ~/projects/web
"""
NARROWER_PLAIN_TOOL = """\
  made-up line 9
  made-up line 10
    Field 1/1
    Allow the madeup MCP server to run tool "note"?

    text: a made-up note

    › 1. Allow   Run the tool and continue
      2. Cancel  Cancel this tool call
    enter to submit | esc to cancel

  gpt-5.5 default · ~/projects/web
"""
NARROWER_SHORTER_3_PLAIN_QUESTION = """\
    Choose an option.

    › 1. Option 1  First choice.
      2. Option 2  Second choice.
      3. Option 3  Third choice.

    tab to add notes | enter to submit answer | esc to interrupt

  gpt-5.5 default · ~/projects/web
"""
NARROWER_SHORTER_3_PLAIN_PLAN = """\
 this directory and its text files.

    Worked for 1m 2s • 1:14 AM
    Implement this plan?
  › 1. Yes, implement this plan          Switch to Default and start coding
    2. Yes, clear context and implement  Start a fresh thread (current context: 2% used)
    3. No, stay in Plan mode             Continue planning with the model
    enter select · esc back

  gpt-5.5 default · ~/projects/web
"""
NARROWER_SHORTER_3_PLAIN_TRUST = """\
    risk of prompt injection. Trusting the directory allows project-local config, hooks, and exec
    policies to load.
  › 1. Yes, continue
    2. No, quit
    Press enter to continue

  gpt-5.5 default · ~/projects/web
"""
NARROWER_SHORTER_3_PLAIN_RATE_LIMIT = """\
    Switch to a model with lower credit usage?

  › 1. Switch to the smaller model
    2. Keep current model
    3. Keep current model (never show again)

  gpt-5.5 default · ~/projects/web
"""
NARROWER_SHORTER_3_PLAIN_TOOL = """\
    Allow the madeup MCP server to run tool "note"?

    text: a made-up note

    › 1. Allow   Run the tool and continue
      2. Cancel  Cancel this tool call
    enter to submit | esc to cancel

  gpt-5.5 default · ~/projects/web
"""
SHORTER_3_RULED_PLAN = """\
    # Add a directory README

    ## Summary
    Create README.md with a brief overview of this directory and its text files.

    Worked for 1m 2s • 1:14 AM
    Implement this plan?
  › 1. Yes, implement this plan          Switch to Default and start coding
    2. Yes, clear context and implement  Start a fresh thread (current context: 2% used)
    3. No, stay in Plan mode             Continue planning with the model
    enter select · esc back
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo
"""
SHORTER_3_RULED_TRUST = """\
  > You are in /home/me/projects/web
    Do you trust the contents of this directory? Working with untrusted contents comes with higher
    risk of prompt injection. Trusting the directory allows project-local config, hooks, and exec
    policies to load.
  › 1. Yes, continue
    2. No, quit
    Press enter to continue
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo
"""
SHORTER_3_RULED_RATE_LIMIT = """\
    Approaching rate limits
    Switch to a model with lower credit usage?

  › 1. Switch to the smaller model
    2. Keep current model
    3. Keep current model (never show again)
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo
"""
SHORTER_3_RULED_TOOL = """\
    Field 1/1
    Allow the madeup MCP server to run tool "note"?

    text: a made-up note

    › 1. Allow   Run the tool and continue
      2. Cancel  Cancel this tool call
    enter to submit | esc to cancel
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo
"""
SHORTER_7_RULED_PLAN = """\

    Worked for 1m 2s • 1:14 AM
    Implement this plan?
  › 1. Yes, implement this plan          Switch to Default and start coding
    2. Yes, clear context and implement  Start a fresh thread (current context: 2% used)
    3. No, stay in Plan mode             Continue planning with the model
    enter select · esc back
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo
"""
NARROWER_RULED_PLAN = """\
    Create README.md with a brief overview of this directory and its text files.

    Worked for 1m 2s • 1:14 AM
    Implement this plan?
  › 1. Yes, implement this plan          Switch to Default and start coding
    2. Yes, clear context and implement  Start a fresh thread (current context: 2% used)
    3. No, stay in Plan mode             Continue planning with the model
    enter select · esc back
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo
"""
NARROWER_SHORTER_3_RULED_PLAN = """\
    Worked for 1m 2s • 1:14 AM
    Implement this plan?
  › 1. Yes, implement this plan          Switch to Default and start coding
    2. Yes, clear context and implement  Start a fresh thread (current context: 2% used)
    3. No, stay in Plan mode             Continue planning with the model
    enter select · esc back
────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo
"""
CUT_PLAN = """\
    # Add a directory README

    ## Summary
    Create README.md with a brief overview of this directory and its text files.

    Worked for 1m 2s • 1:14 AM
    Implement this plan?
  › 1. Yes, implement this plan          Switch to Default and start coding
    2. Yes, clear context and implement  Start a fresh thread (current context: 2% used)
    3. No, stay in Plan mode             Continue planning with the model
    enter select · esc back
"""
CUT_TRUST = """\
  > You are in /home/me/projects/web
    Do you trust the contents of this directory? Working with untrusted contents comes with higher
    risk of prompt injection. Trusting the directory allows project-local config, hooks, and exec
    policies to load.
  › 1. Yes, continue
    2. No, quit
    Press enter to continue
"""
CUT_RATE_LIMIT = """\
    Approaching rate limits
    Switch to a model with lower credit usage?

  › 1. Switch to the smaller model
    2. Keep current model
    3. Keep current model (never show again)
"""
SAME_QUESTION = """\
  Question 1/1 (1 unanswered)
  Choose an option.

  › 1. Option 1  First choice.
    2. Option 2  Second choice.
    3. Option 3  Third choice.

  tab to add notes | enter to submit answer | esc to interrupt
"""
SAME_TOOL = """\
  Field 1/1
  Allow the madeup MCP server to run tool "note"?

  text: a made-up note

  › 1. Allow   Run the tool and continue
    2. Cancel  Cancel this tool call
  enter to submit | esc to cancel
"""
