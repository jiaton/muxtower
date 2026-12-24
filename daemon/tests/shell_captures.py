"""The input box in shell mode, as Claude Code 2.1.357 and Codex 0.177.3 draw it: the end of the screen. <agent>_<what
is in it>_<columns>. Words and names made up. NAMED: in a session with a name of 35 letters or more."""

CLAUDE_EMPTY_45 = """\
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ Do the made-up thing

● Done.

✻ Cogitated for 0s · done 3:50 PM


─────────────────────────────────────────────
!  
─────────────────────────────────────────────
  ! for shell mode
"""

CLAUDE_EMPTY_110 = """\
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ Do the made-up thing

● Done.

✻ Sautéed for 0s · done 3:52 PM


──────────────────────────────────────────────────────────────────────────────────────────────────────────────
!  
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  ! for shell mode
"""

CLAUDE_COMMAND_45 = """\
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ Do the made-up thing

● Done.

✻ Cooked for 0s · done 3:50 PM


─────────────────────────────────────────────
! echo made-up 
─────────────────────────────────────────────
  ! for shell mode
"""

CLAUDE_COMMAND_110 = """\
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ Do the made-up thing

● Done.

✻ Baked for 0s · done 3:52 PM


──────────────────────────────────────────────────────────────────────────────────────────────────────────────
! echo made-up 
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  ! for shell mode
"""

CLAUDE_LONG_45 = """\
❯ Do the made-up thing

● Done.

✻ Sautéed for 0s · done 3:50 PM


─────────────────────────────────────────────
! echo a made-up command that is long      
  enough to go on over a second line of the
  box
─────────────────────────────────────────────
  ! for shell mode
"""

CLAUDE_LONG_110 = """\
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ Do the made-up thing

● Done.

✻ Brewed for 0s · done 3:52 PM


──────────────────────────────────────────────────────────────────────────────────────────────────────────────
! echo a made-up command that is long enough to go on over a second line of the box 
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  ! for shell mode
"""

CLAUDE_NAMED_EMPTY_45 = """\
 ▝▝   ▝▝   ~/demo


❯ Do the made-up thing

● Done.

✻ Churned for 0s · done 3:50 PM


                         ◐ medium · /effort
 Made-up worker with 35 characters in-snug… ─
!  
─────────────────────────────────────────────
  ! for shell mode
"""

CLAUDE_NAMED_EMPTY_110 = """\
 ▝▝   ▝▝   ~/demo


❯ Do the made-up thing

● Done.

✻ Cooked for 0s · done 3:52 PM


                                                                                          ◐ medium · /effort
───────────────────────────────────────────────────────── Made-up worker with 35 characters in-serene-sutton ─
!  
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  ! for shell mode
"""

CLAUDE_NAMED_COMMAND_45 = """\
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ Do the made-up thing

● Done.

✻ Baked for 0s · done 3:50 PM


────── Made-up worker with 35 characters in ─
! echo made-up 
─────────────────────────────────────────────
  ! for shell mode
"""

CLAUDE_NAMED_COMMAND_110 = """\
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ Do the made-up thing

● Done.

✻ Sautéed for 0s · done 3:52 PM


─────────────────────────────────────────────────────────────────────── Made-up worker with 35 characters in ─
! echo made-up 
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  ! for shell mode
"""

CLAUDE_RAN_45 = """\
✻ Baked for 0s · done 3:50 PM

! echo made-up                               
  ⎿  made-up

● Done.

✻ Crunched for 0s · done 3:50 PM


─────────────────────────────────────────────
❯              
─────────────────────────────────────────────
  ⏸ manual mode on · ? for shortcuts
"""

CLAUDE_RAN_110 = """\
✻ Crunched for 0s · done 3:52 PM

! echo made-up                                                                                                
  ⎿  made-up

● Done.

✻ Sautéed for 0s · done 3:52 PM


──────────────────────────────────────────────────────────────────────────────────────────────────────────────
❯              
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏸ manual mode on · ? for shortcuts
"""

CLAUDE_DRAFT_45 = """\
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ Do the made-up thing

● Done.

✻ Brewed for 0s · done 3:50 PM


─────────────────────────────────────────────
❯ half a draft! and more 
─────────────────────────────────────────────
  ⏸ manual mode on
"""

CLAUDE_DRAFT_110 = """\
▝▜██████▀  Opus 5.6 · API Usage Billing
 ▝▝   ▝▝   ~/demo


❯ Do the made-up thing

● Done.

✻ Sautéed for 0s · done 3:52 PM


──────────────────────────────────────────────────────────────────────────────────────────────────────────────
❯ half a draft! and more 
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  ⏸ manual mode on
"""

CODEX_EMPTY_45 = """\
  performance at a lower cost.


› Made-up title


• Done.

  Worked for <1s • 15:51

─────────────────────────────────────────────
!
─────────────────────────────────────────────
  made-up-model default · ~/demo · Made-up title
       Shell mode · ⚠ 1 warning · f2 to view
"""

CODEX_EMPTY_110 = """\
  Tip: Maximize usage with GPT-6.1 Sol. Try it on complex work for near-Astra performance at a lower cost.


› Made-up title


• Done.

  Worked for <1s • 15:57

──────────────────────────────────────────────────────────────────────────────────────────────────────────────
!
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo · Made-up title
                                                                        Shell mode · ⚠ 1 warning · f2 to view
"""

CODEX_COMMAND_45 = """\
  performance at a lower cost.


› Made-up title


• Done.

  Worked for <1s • 15:51

─────────────────────────────────────────────
! echo made-up
─────────────────────────────────────────────
  made-up-model default · ~/demo · Made-up title
       Shell mode · ⚠ 1 warning · f2 to view
"""

CODEX_COMMAND_110 = """\
  Tip: Maximize usage with GPT-6.1 Sol. Try it on complex work for near-Astra performance at a lower cost.


› Made-up title


• Done.

  Worked for <1s • 15:57

──────────────────────────────────────────────────────────────────────────────────────────────────────────────
! echo made-up
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo · Made-up title
                                                                        Shell mode · ⚠ 1 warning · f2 to view
"""

CODEX_LONG_45 = """\
  Tip: Maximize usage with GPT-6.1 Sol. Try
  it on complex work for near-Astra
  performance at a lower cost.

─────────────────────────────────────────────
! echo a made-up command that is long enough
  to go on over a second line of the box
─────────────────────────────────────────────
  made-up-model default · ~/demo
                                  Shell mode
"""

CODEX_LONG_110 = """\

  >_ OpenAI Codex (v0.177.3)
     ~/demo

  Tip: Maximize usage with GPT-6.1 Sol. Try it on complex work for near-Astra performance at a lower cost.

──────────────────────────────────────────────────────────────────────────────────────────────────────────────
! echo a made-up command that is long enough to go on over a second line of the box
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo
                                                                                                   Shell mode
"""

CODEX_RAN_45 = """\
  performance at a lower cost.

• You ran echo made-up
  └ made-up

  Worked for <1s • 15:51

─────────────────────────────────────────────
› Ask Codex to do anything
─────────────────────────────────────────────
  made-up-model default · ~/demo
  ← for agents · ? for shortcuts
"""

CODEX_RAN_110 = """\
  Tip: Maximize usage with GPT-6.1 Sol. Try it on complex work for near-Astra performance at a lower cost.

• You ran echo made-up
  └ made-up

  Worked for <1s • 15:58

──────────────────────────────────────────────────────────────────────────────────────────────────────────────
› Ask Codex to do anything
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo
  ← for agents · ? for shortcuts
"""

CODEX_DRAFT_45 = """\
  >_ OpenAI Codex (v0.177.3)
     ~/demo

  Tip: Maximize usage with GPT-6.1 Sol. Try
  it on complex work for near-Astra
  performance at a lower cost.

─────────────────────────────────────────────
› half a draft! and more
─────────────────────────────────────────────
  made-up-model default · ~/demo
"""

CODEX_DRAFT_110 = """\

  >_ OpenAI Codex (v0.177.3)
     ~/demo

  Tip: Maximize usage with GPT-6.1 Sol. Try it on complex work for near-Astra performance at a lower cost.

──────────────────────────────────────────────────────────────────────────────────────────────────────────────
› half a draft! and more
──────────────────────────────────────────────────────────────────────────────────────────────────────────────
  made-up-model default · ~/demo
"""
