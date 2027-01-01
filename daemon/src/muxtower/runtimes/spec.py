"""Runtime definitions loaded from TOML: shipped defaults in runtimes/defaults/, and the owner's files in
$XDG_CONFIG_HOME/muxtower/runtimes/. An owner's file naming a shipped runtime overlays it: only what it says
changes (`runtimes/overlay.py`), unless it says `replace = true` (then it replaces it, as before); a file with a
new name adds a runtime."""

import copy
import hashlib
import json
import logging
import re
import time
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import Enum
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StrictBool, field_validator, model_validator

from muxtower.agent_text import truncate
from muxtower.agents.logins.registry import LOGIN_ADAPTERS
from muxtower.agents.plugins import PROCESS_PLUGINS
from muxtower.matching import TIMED_OUT, BoundedPattern, Found, Unfinished
from muxtower.runtimes.box import BoxState
from muxtower.runtimes.cells import cells as _cells
from muxtower.runtimes.cells import wide as _wide
from muxtower.runtimes.concierge_config import (
    OWN_HOST_TOOLS,
    ConciergeConfig,
    checked_concierge,
    within_own_host_tools,
)
from muxtower.runtimes.errors import Errors, ErrorsConfig
from muxtower.runtimes.faint import is_faint
from muxtower.runtimes.ghost import GhostConfig, faint_at, ghost_only
from muxtower.runtimes.goes_on import GoesOnSaid, Lines
from muxtower.runtimes.icons import Icon, read_icon, read_marks
from muxtower.runtimes.interaction import Interaction, InteractionConfig
from muxtower.runtimes.kinds import ATOMIC, MERGE_ORDERED_KEYED, MERGE_SET, MERGE_TABLE
from muxtower.runtimes.layout import Layout, LayoutConfig
from muxtower.runtimes.models import APPROVABLE_STATES, DIALOG, PANEL, AgentState, Option, Queue
from muxtower.runtimes.patterns import DOTALL, MULTILINE, ScreenPattern
from muxtower.runtimes.resets import reset_time, usable_formats
from muxtower.runtimes.running import may_ask
from muxtower.runtimes.side_pane import ANSI as ANSI
from muxtower.runtimes.side_pane import without_side_pane
from muxtower.sessions.transcript_formats import TRANSCRIPT_FORMATS
from muxtower.sources.linked import LINKED_PROTOCOLS, pins_loopback
from muxtower.summaries.cli import SUMMARIZERS
from muxtower.tokens.spec import UsageConfig, checked_usage

logger = logging.getLogger("muxtower.runtimes")
SLASH_NAME = re.compile(r"[A-Za-z][\w:-]{0,63}")  # a command word an agent may send (`agent_slash_commands`)


class Step(BaseModel):
    """One thing to send: literal text (may contain "{option}") or a tmux key name."""

    text: str | None = None
    key: str | None = None


_FRAME = "╌─━│┃╎┆┊"


def _text_of(block: str) -> list[str]:
    """A dialog's lines as text: stripped, blank ones and lines that only frame it (╌╌╌) dropped, a frame's
    left edge (│) taken off."""
    out = []
    for line in block.splitlines():
        text = line.strip()
        if text[:1] in ("│", "┃"):
            text = text[1:].strip()
        if text and text.strip(_FRAME):
            out.append(text)
    return out


def _anchored(pattern: str) -> str:
    """A pattern that opens with a lookahead is tried at every position of the screen, and each try scans
    to its end (screens are matched with DOTALL): quadratic, tens of milliseconds a pane a second."""
    if pattern.startswith("(?=") or pattern.startswith("(?!"):
        raise ValueError(f"pattern {pattern!r} opens with a lookahead: anchor it, \\A(?=…)")
    return pattern


class RuleConfig(BaseModel):
    name: str
    state: AgentState
    pattern: str
    # Look only from the line the conversation's last item starts on (`RuntimeConfig.layout`) to the bottom of the
    # screen, so the same words said before it do not count. What an owner's `last_lines` is read as. For a rule of
    # work, idle or an error; a dialog's is read where a dialog can be. Without a `[layout]` the rule is left out.
    since_last_item: StrictBool = False
    # Look only at what is above the input box (`RuntimeConfig.prompt`), while it shows: the end of the
    # conversation, for a sign that only counts as the last thing said (an error the agent ended on).
    above_prompt: bool = False
    # Look only at the last item of the conversation (`RuntimeConfig.layout`), wherever it is and however long: for a
    # sign that only counts as the last thing said or done.
    # An error's words are the pattern's group "detail", where it has one.
    last_item: StrictBool = False
    # Look only at the dialog at the bottom (`RuntimeConfig.layout`, its `dialog`): from the line it opens with, or,
    # when that is not known (taller than the pane, say), its choices with the question right above and what is under.
    dialog: StrictBool = False
    # With `dialog`, for one drawn with no such line, before any conversation: the line it opens with instead.
    title: str | None = None
    # With `dialog`, for one told by what it asks: look only at the question right above its choices, those choices and
    # what is under them. What a dialog quotes (a plan, a command, a file) names no dialog then. Without choices of
    # its own on the screen the rule does not match.
    own_words: StrictBool = False
    # Look only at what is under the input box's edge (`LayoutConfig.closing`), all of it, while the box shows.
    status_bar: StrictBool = False
    takes_text: StrictBool = False
    login: StrictBool = False
    deliver_after: StrictBool = False
    # A question of the agent's that the runtime's `[deny]` keys leave whole, at once, seen on the real agent: the owner
    # may skip it and send a held message in its place (`PendingAction.can_skip`). Off for every other dialog.
    skippable: StrictBool = False
    # This dialog (or panel) replaces the normal input box, so it cannot be one above it: not tried while the box shows.
    replaces_prompt: StrictBool = False
    # This dialog shows under the input box, which stays drawn above it (Antigravity's quota dialog): tried only
    # while the box shows, on the lines below the box's opening (the end of the `prompt` match), never the
    # conversation above it.
    below_prompt: StrictBool = False
    # Its choices (`pattern`'s group "choices") have a description under each, in the label's own column (a dialog that
    # tells them apart only by colour): what a line that opens a choice looks like, the whole of it, its sign too. The
    # lines down to the next one are its description, which joins the label ("Switch model · Continue with another
    # model"); the cursor is only ever on a label. A second line of a description is one only where the pane's width
    # says why it was wrapped: the next line's first word had no room on it. Else it can be a choice this does not
    # name, and an arrow would stop there: no choices then, nor where the width is not known. A list may also have no
    # description at all; one under some choices only is not read.
    choice_label: str | None = None
    # Its choices take several lines, and nothing says which of them open one: the dialog is told without choices. What
    # an owner's `choice_lines` is read as, where there is no `choice_label`.
    choices_unknown: StrictBool = False
    # When the limit it shows lifts (`Classification.resets_at`): a pattern searched in the text the rule
    # matched, its group "at" (else its first) the time as the screen says it, read with the first of
    # `resets_formats` (strptime) that fits (`runtimes/resets.py`).
    resets: str | None = None
    resets_formats: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    # What kind of prompt it is, when the app shows it its own way (`peer_message`: a message from another
    # agent session, held for the owner to deliver or deny), and who it is from: group 1 of `sender`. `panel`
    # (with a state that asks nothing, `idle`): the agent's own screen the owner opened, e.g. its settings; the
    # agent's state is then what its hooks say, and no choices are read off it (`PANEL`).
    kind: str | None = None
    sender: str | None = None
    # Its choices are a list of settings, each showing its value in one column ("Thinking mode     on"): a line
    # there without a value is a note the list draws, never a choice (`_notes`). Off by default: in another menu
    # (a permission's, a question's) labels with aligned gaps would lose a choice, and with it a way to answer.
    menu_notes: StrictBool = False
    # What it is about, for a rule that knows better than `[context] detail`: tried in their place, on the
    # same text (the dialog from its top line). A dialog the rules do not know by name says its title.
    detail: Annotated[list[str] | None, ATOMIC] = None
    # The keys that say no to this dialog, in place of the runtime's `[deny] send`: for one whose Escape goes
    # somewhere else (Codex's folder trust: back to a screen of its own), never to a refusal.
    deny: Annotated[list[Step] | None, ATOMIC] = None
    # The owner's text waits while it shows, even where the runtime sends text into its dialogs
    # (`hold_dialog_input = false`): one whose Enter would answer it.
    hold_input: StrictBool = False
    # A catch-all: it sees that a dialog is up, not which one (its title cut off by a short pane, or one not known). It
    # may be a trust prompt or a sign-in, so no agent answers it (`SessionDirectory.owners_prompt`).
    unnamed: StrictBool = False
    # The agent's workspace-trust dialog, which muxtower may answer for a folder of the team's own repository
    # (`teamtrust/`): a `needs_trust` dialog whose `detail` is the folder it asks about, never one that asks to
    # trust an MCP server, bypass mode or hooks. Needs the runtime's `[trust]`.
    team_trust: StrictBool = False
    # With `team_trust`: the pattern of the choice that trusts the folder, which team trust picks itself (muxtower
    # recommends no trust choice: [approve.prefer] lists none for needs_trust).
    trust_option: str | None = None
    # With `team_trust`: what the dialog says when trusting the folder trusts its whole repository (every worktree,
    # every subfolder). Then, or when it cannot be told (no pattern), team trust compares all of that; only a dialog
    # that surely asks about the folder alone gets the narrower comparison (`teamtrust/compare.py`).
    scope_repository: str | None = None

    @model_validator(mode="after")
    def dialog_flags(self) -> "RuleConfig":
        if (self.takes_text or self.login or self.deliver_after) and self.state not in APPROVABLE_STATES:
            raise ValueError("dialog flags require a dialog state")
        if self.kind == PANEL and (self.state in APPROVABLE_STATES or self.takes_text or self.login or self.sender):
            raise ValueError("a panel asks nothing: give it a state that is no prompt, and no dialog flags")
        if self.deliver_after and (self.takes_text or self.login):
            raise ValueError("text and login dialogs cannot deliver held input")
        if self.skippable and (
            self.state != AgentState.NEEDS_ANSWER
            or self.deny is not None
            or self.kind
            or self.takes_text
            or self.login
            or self.unnamed
        ):
            raise ValueError("skippable is for a question told by its name, left by the runtime's own deny keys")
        if (self.deny is not None or self.hold_input or self.unnamed) and self.state not in APPROVABLE_STATES:
            raise ValueError("deny, hold_input and unnamed are for a dialog: give it a dialog state")
        if self.team_trust and (self.state != AgentState.NEEDS_TRUST or not self.detail or not self.trust_option):
            raise ValueError(
                "team_trust is for a needs_trust dialog with a detail pattern (the folder it names) and a trust_option"
            )
        if (self.trust_option or self.scope_repository) and not self.team_trust:
            raise ValueError("trust_option and scope_repository are for a team_trust rule")
        if self.below_prompt and (self.state not in APPROVABLE_STATES or self.replaces_prompt or self.above_prompt):
            raise ValueError("below_prompt is for a dialog under the input box: a dialog state, not replaces_prompt")
        if self.last_item and (self.above_prompt or self.state in APPROVABLE_STATES):
            raise ValueError("last_item is a place of its own, and not a dialog's: no above_prompt")
        if self.status_bar and (self.last_item or self.above_prompt or self.state in APPROVABLE_STATES):
            raise ValueError("status_bar is a place of its own, and not a dialog's: no last_item, no above_prompt")
        if self.dialog and (self.state not in APPROVABLE_STATES or self.below_prompt):
            raise ValueError("dialog is for a dialog of its own: a dialog state, not below_prompt")
        if (self.title or self.own_words) and not self.dialog:
            raise ValueError("title and own_words are for a dialog rule")
        if self.last_item or self.status_bar or self.state in APPROVABLE_STATES:  # a place of its own already
            self.since_last_item = False
        if self.choice_label is not None:
            if self.state not in APPROVABLE_STATES or self.dialog or "(?P<choices>" not in self.pattern:
                raise ValueError('choice_label is for a dialog whose pattern has a group "choices", not with dialog')
            self.choices_unknown = False
        # A reset time is a detail of the rule: what cannot read one drops (logged), never the rule or its file.
        self.resets_formats = usable_formats(self.resets_formats, f"rule {self.name}")
        if bool(self.resets) != bool(self.resets_formats):
            said = "no reset format it can use" if self.resets else "no resets pattern"
            logger.error("ignoring resets of rule %s: %s", self.name, said)
            self.resets, self.resets_formats = None, []
        return self

    @field_validator("pattern")
    @classmethod
    def anchored_lookahead(cls, pattern: str) -> str:
        return _anchored(pattern)

    @field_validator("detail")
    @classmethod
    def anchored_detail(cls, patterns: list[str] | None) -> list[str] | None:
        return [_anchored(p) for p in patterns] if patterns is not None else None

    @field_validator("resets")
    @classmethod
    def anchored_resets(cls, pattern: str | None) -> str | None:
        return _anchored(pattern) if pattern is not None else None


class MenuConfig(BaseModel):
    """How a dialog's choices look: one line starts with the cursor glyph, the other choices sit in the
    same column right above/below it, optionally numbered ("1. Yes")."""

    # A cursor shared with the composer is ambiguous. Only a dialog rule's "choices" capture
    # identifies rows then. Hook-only and free-standing label searches get no targets.
    rule_only: StrictBool = False
    cursor: str = "❯"
    # Other glyphs a dialog of its marks the highlighted choice with, tried when none shows `cursor` (Codex's
    # first-start sign-in uses ">").
    other_cursors: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    # Lines inside a list that are never a choice, whatever their column (searched in the stripped line): a
    # scroll hint ("↓ 20 more", "▼ 3 more below"), a search field ("⌕ Search settings…"). They end the block.
    not_choices: Annotated[list[str], MERGE_SET] = Field(
        default_factory=lambda: [
            r"^[↑↓▲▼⬆⬇][ \t]*\d+[ \t]+more\b",
            r"^\d+[ \t]+more[ \t]+(?:above|below)\b",
            r"^[⌕🔍]",
        ]
    )
    # A line right above or below a list that says it goes on out of sight (searched in the stripped line; never a
    # choice). The group with its count says where: `above`, `below`, `some` (not said which), or `lines`, which tells
    # it only under the list. "↑ 9 more lines" is none: Claude Code counts so the lines of a tall dialog's text that
    # scrolled off, right under choices that all show.
    hidden_choices: Annotated[list[str], MERGE_SET] = Field(
        default_factory=lambda: [
            r"^[↑▲⬆][ \t]*(?P<above>\d+)[ \t]+more\b(?![ \t]+lines?$)",
            r"^(?P<above>\d+)[ \t]+more[ \t]+above\b",
            r"^[↓▼⬇][ \t]*(?P<below>\d+)[ \t]+more\b(?![ \t]+lines?$)",
            r"^(?P<below>\d+)[ \t]+more[ \t]+below\b",
            r"^[↓▼⬇][ \t]*(?P<lines>\d+)[ \t]+more[ \t]+lines?$",
            r"^\+(?P<some>\d+)[ \t]+more[ \t]+(?:options?|choices?)$",
        ]
    )

    # The checkbox a choice of a list to tick starts with ("[ ] ", "[✔] ", "◯ "), matched at the choice's text,
    # its whole match the checkbox: the label starts where it ends. In such a list a line indented deeper than
    # the choices continues the one above only from that column on (a wrapped label lines up with the label);
    # one less deep without a checkbox of its own is a row of its own, the list's action (a multi-select's
    # submit row, "    Submit" under "  [✔] docs"). Without any, every deeper line continues the choice above.
    checkboxes: Annotated[list[str], MERGE_SET] = Field(default_factory=list)

    # The row of a question's choices where the owner writes an answer of their own, while it is empty ("Type
    # something else"): its whole label, after its number and checkbox. Text is typed with the cursor on it. None:
    # this agent has no such row, and its questions offer none.
    free_text: Annotated[list[str], MERGE_SET] = Field(default_factory=list)

    @field_validator("not_choices", "hidden_choices", "checkboxes", "free_text")
    @classmethod
    def anchored_patterns(cls, patterns: list[str]) -> list[str]:
        return [_anchored(p) for p in patterns]


PlanPick = Literal["auto", "manual"]


class PlanChoicesConfig(BaseModel):
    """What a plan's approving choices mean, by label: patterns tried in order. `auto`: go on without asking about each
    edit; `manual`: go on, each edit approved by the owner. The setting `approval.plan` says which Approve picks."""

    auto: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    manual: Annotated[list[str], ATOMIC] = Field(default_factory=list)


class ApproveConfig(BaseModel):
    # Per state: label patterns tried in order; the first matching option is chosen. An empty list means
    # "never pick for me": approving that state needs an explicit option.
    prefer: Annotated[dict[AgentState, list[str]], MERGE_TABLE] = Field(default_factory=dict)
    # Of a plan (`plan_review`), unless `prefer` lists that state. Unset: a plan is picked like any other state.
    plan: Annotated[PlanChoicesConfig | None, MERGE_TABLE] = None
    # Fallback for every state when no preferred label is on screen.
    default: Annotated[list[str], ATOMIC] = Field(default_factory=lambda: [r"^Yes\b"])
    up_key: str = "Up"
    down_key: str = "Down"
    confirm_key: str = "Enter"
    # Its dialogs pick an option by its number: a digit typed while one shows answers it (the app then sends the
    # digits 1-9 as keys from the terminal view's empty message box, `Capabilities.digits_pick`). Off unless a
    # runtime's dialogs were seen to work so: a digit that does something else there would answer wrongly.
    digits_pick: bool = False


class DenyConfig(BaseModel):
    send: Annotated[list[Step], ATOMIC] = Field(default_factory=lambda: [Step(key="Escape")])


class PanelConfig(BaseModel):
    """The agent's own panel the owner opened (a rule's `kind = "panel"`): the keys that close it. Unset: the
    runtime's `[deny] send`."""

    close: Annotated[list[Step] | None, ATOMIC] = None


class SuggestionConfig(BaseModel):
    """The prompt an agent suggests in its empty input line after a turn (Claude Code draws it faint), and
    the keys that take and send it. Read from the input box's line (`prompt_line`, group 1, on the plain
    screen), and believed only when that line is drawn in `style` (on the screen with its colours): text
    typed there is not."""

    prompt_line: str
    style: str
    accept: Annotated[list[Step], ATOMIC] = Field(default_factory=lambda: [Step(key="Right"), Step(key="Enter")])


class SendQueuedConfig(BaseModel):
    """Messages typed while the agent works wait in its queue; the keys that make it take them in at once, for
    an agent that has such keys. `shown` says a message waits: searched from the last message drawn above the input
    box down to the box (blank lines dropped). `box_empty` matches the input box only while nothing is typed
    in it: the keys send a half-written draft too. For a runtime with a `[layout]`, which says what a message
    opens with."""

    shown: str
    box_empty: str
    keys: Annotated[list[Step], ATOMIC]

    @field_validator("shown", "box_empty")
    @classmethod
    def anchored_patterns(cls, pattern: str) -> str:
        return _anchored(pattern)


class BackgroundTasksConfig(BaseModel):
    """What an agent still runs in the background, as its status bar says it under the input box: only shown
    (`Session.background_tasks`), never a part of its state. Each pattern in `lines` is searched along each line below
    the box, and its group 1 is one thing told: a count and a kind the pattern names, no other words of the screen.
    Nothing is told while the box does not show: there the conversation's words could be taken for the bar's."""

    lines: Annotated[list[str], ATOMIC]
    # The same read more loosely, for one question alone: whether a helper of its agent's may still run, before a line
    # of muxtower's is typed there (`Runtime.helpers_may_run`). Also what a narrow pane cut: a wrong yes costs the
    # owner a tap, a wrong no types where a helper may ask at any moment. Only on a line that opens with `bar`.
    loose: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    bar: str = "^"

    @field_validator("lines", "loose")
    @classmethod
    def anchored_task_patterns(cls, patterns: list[str]) -> list[str]:
        return [_anchored(p) for p in patterns]


class SubmitConfig(BaseModel):
    """How to tell that a message typed into the input box was sent (`terminal/submit.py`). Characters that reach
    the agent in one read with the Enter behind them can be taken for a paste, the Enter for a new line in it
    (Claude Code past about 64 characters, CJK or not): the message then sits in the box, unsent. Proof that it
    went: one of `hook_events` after it was typed, or the box no longer holding it. Without proof after
    `retry_after` seconds, while the box holds exactly what was typed (whitespace aside: the box wraps; or
    `pasted`, the agent's token for it), the `retry_key` is pressed, up to `retries` times, `give_up_after` seconds
    after the first and twice as long after each next; still there then, the session says "typed but not sent"
    (`Session.unsent`). A box holding anything else is never touched.

    What it cannot tell: a hook that does not say its prompt counts whatever prompt it is for; and without `pasted`,
    a box that shows a paste as a token never holds it exactly, so no Enter is pressed for it again. Nor for words
    the terminal draws as others (Codex in tmux, an emoji joined of several)."""

    # The input box, down to the bottom of the screen, group 1 what is typed in it: only for a runtime whose layout does
    # not say it (`LayoutConfig.typed`), and needed there. Two such boxes on one screen: which one shows is not known.
    box: str | None = None
    # A picture pasted in shows in the box as this (Claude Code: "[Image #2]"); without it a message with
    # pictures is not checked.
    image: str | None = None
    # A long paste shows in the box as this, not as its text, spaces as drawn. It must say how much was pasted, or it
    # could be the owner's own paste: the group `lines` (its new lines; not matched: none) or `chars` (its characters).
    pasted: str | None = None
    # The box's first line, with its colours, while it shows a placeholder or a suggestion (drawn faint), not
    # typed text. A message is typed only into an empty box: one holding text (a draft, an unsent message)
    # refuses it (409), as what is typed would join it. Without it, any text there counts as typed.
    placeholder: str | None = None
    # Ghost text (a placeholder, a suggested prompt) by how it is drawn and where the cursor is, for an agent
    # that draws it in more than one style (`runtimes/ghost.py`); a box holding only that is empty too.
    ghost: Annotated[GhostConfig | None, MERGE_TABLE] = None
    # The box takes no message now, though it shows and may be empty: the box's own first line as one of these, each
    # group it matches drawn faint (in full colour the same words are a draft). A task is held then, and says why.
    disabled: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    hook_events: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    retry_key: str = "Enter"
    retry_after: float = Field(default=1.5, ge=0.2, le=10)
    give_up_after: float = Field(default=2.0, ge=0.2, le=10)
    retries: int = Field(default=2, ge=1, le=4)

    @field_validator("box", "image", "pasted", "placeholder")
    @classmethod
    def anchored_patterns(cls, pattern: str | None) -> str | None:
        return _anchored(pattern) if pattern else pattern

    @field_validator("disabled")
    @classmethod
    def says_what_is_faint(cls, patterns: list[str]) -> list[str]:
        for pattern in patterns:
            if not BoundedPattern(_anchored(pattern)).compiled.groups:
                raise ValueError("disabled needs a group: what is drawn faint")
        return patterns

    @field_validator("pasted")
    @classmethod
    def says_how_much(cls, pattern: str | None) -> str | None:
        if pattern and "(?P<lines>" not in pattern and "(?P<chars>" not in pattern:
            raise ValueError("pasted needs a group named lines or chars")
        return pattern

    def wait_after(self, presses: int) -> float:
        """Seconds to look for proof after the first Enter (0 pressed again), or after the nth one pressed again."""
        return self.retry_after if presses == 0 else self.give_up_after * 2 ** (presses - 1)

    @property
    def verdict_after(self) -> float:
        """Seconds from the first Enter to "typed but not sent", at the longest."""
        return sum(self.wait_after(n) for n in range(self.retries + 1))


class TrustConfig(BaseModel):
    """What a folder makes its agent run once it is trusted, compared with a team folder's before muxtower
    trusts it for the owner (`teamtrust/compare.py`). Paths are relative to a folder, looked up at every level from
    the folder up to its work tree's root, and at any depth of every worktree the trust covers."""

    # Files muxtower reads as settings: each absent in both, or byte-identical; and none may define a command.
    settings: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # Directories (skills, hooks…): each absent, or a byte-identical subset of the team folder's.
    directories: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # In a settings file (a JSON object), a key that runs commands once trusted (hooks, a helper, plugins), at
    # its top level: present and not empty or false, the owner answers. One ending in `*` is a suffix match
    # from the start (`*Helper`: any key ending in Helper).
    command_keys: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # In a settings file, an object of servers (`mcpServers`): any one with a `command` or `args` runs one.
    server_keys: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # In a settings file, the list of what the agent may run without asking (dotted: `permissions.allow`), and the
    # tools whose rules there decline (`Bash`: the entry `Bash`, or `Bash(…)`): settings that pre-approve them.
    allow_key: str = ""
    allow_rules: Annotated[list[str], MERGE_SET] = Field(default_factory=list)
    # Folder names never looked into when every [trust] item of a repository is searched for at any depth
    # (dependencies and build output, which the repository's own files do not hold): `node_modules`.
    prune: Annotated[list[str], MERGE_SET] = Field(default_factory=list)

    @field_validator("settings", "directories")
    @classmethod
    def relative(cls, paths: list[str]) -> list[str]:
        for path in paths:
            parts = path.strip("/").split("/")
            if path.startswith("/") or not path.strip("/") or ".." in parts or "." in parts:
                raise ValueError(f"{path!r}: a path relative to a folder, inside it")
        return [p.strip("/") for p in paths]

    @field_validator("prune")
    @classmethod
    def names(cls, names: list[str]) -> list[str]:
        for name in names:
            if not name or "/" in name or name in (".", "..", ".git"):
                raise ValueError(f"{name!r}: a folder's name")
        return names


class ContextConfig(BaseModel):
    """What a dialog asks about, read off the screen for whoever approves it elsewhere (`pending.tool_name`
    and `pending.detail`, when no hook said). Searched only where the dialog is (`Runtime.dialog_lines`), from its top
    line on, however tall: the words of an older call or a quoted dialog in the conversation are not it."""

    # The dialog's first line (a rule above it); the last such line counts. Without one, or when none shows,
    # the details are searched in all of the dialog's lines and no tool is read.
    top: str | None = None
    # Group 1 is the tool: matched on the line that the conversation's item right above the dialog starts with (the call
    # it is about). Without a `[layout]`, on the first line going up that is a call, before an earlier top line or a
    # `tool_stop` line (another item) that it does not match; with no `tool_stop` either, no tool is read.
    tool: str | None = None
    tool_stop: str | None = None
    # Tried in order on the dialog from its top line, the first match's group 1 is the detail: its lines
    # stripped, blank ones dropped, cut to `detail_chars`.
    detail: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    detail_chars: int = Field(default=500, ge=20, le=4000)

    @field_validator("top", "tool", "tool_stop")
    @classmethod
    def anchored_tool(cls, pattern: str | None) -> str | None:
        return _anchored(pattern) if pattern else pattern

    @field_validator("detail")
    @classmethod
    def anchored_detail(cls, patterns: list[str]) -> list[str]:
        return [_anchored(p) for p in patterns]


class ServerConfig(BaseModel):
    """The pane's agent serves an API muxtower links to (`sources/linked.py`): which protocol, the arguments that
    make it listen (on 127.0.0.1, its port found through procfs), and how it is told its password (an
    environment variable, through the launch file: never argv)."""

    protocol: str  # a key of LINKED_PROTOCOLS
    args: Annotated[list[str], ATOMIC] = Field(default_factory=list)
    password_env: str = Field(min_length=1, pattern=r"^[A-Z_][A-Z0-9_]*$")
    username: str = Field(min_length=1)


class StopConfig(BaseModel):
    """What follows when muxtower closes a session's pane (`sessions/stopping.py`). An agent that ignores tmux's
    hangup gets SIGTERM `grace_seconds` later, and SIGKILL `grace_seconds` after that: the one process it was noted to
    run as (`sessions/left_running.py`), or, with `escalate`, each of the pane's processes (to 8 generations) that runs
    as its `binary`, with those between it and the pane (a wrapper); by pid, each checked to be the same process. What
    the agent started (its tools, a server) gets the hangup only."""

    grace_seconds: float = Field(default=5.0, ge=1, le=60)
    escalate: StrictBool = False


class PermissionMode(BaseModel):
    """A way to start the agent with more or less asked of the owner: what it adds to the command line."""

    id: str
    label: str
    args: Annotated[list[str], ATOMIC]
    dangerous: bool = False  # nothing asked, or nothing sandboxed: warned about, never an agent's to pick
    usual: bool = False  # what the agent does when its own settings say nothing (its place in the order)
    # Nothing asked and nothing sandboxed: a session in it may hand the same on to one of another runtime that has such
    # a mode (`sessions/inherit.py`). Read from the shipped file only (`Runtime.unrestricted_mode`).
    unrestricted: bool = False
    # The version of its CLI that no longer has this mode (asked with `RuntimeConfig.version_args`): from it on a start
    # in this mode is refused, saying so, never made in another one instead. An older CLI still starts in it.
    gone_in: str | None = Field(default=None, pattern=r"^\d+(\.\d+)*$")


class ModelOption(BaseModel):
    """A model the app offers by name; any other can be typed in."""

    id: str
    label: str


class EffortOption(BaseModel):
    """A reasoning effort level accepted by a runtime at launch."""

    id: str
    label: str


@dataclass(frozen=True)
class Shipped:
    """Marks a RuntimeConfig field that a `replace = true` file leaving it out takes from the shipped file of the
    same name. An overlay (every other owner's file naming a shipped runtime) needs none of it: whatever it leaves
    out is the shipped file's (`runtimes/overlay.py`). It stays so a replacing file behaves as every owner's file
    did before overlays, and the migration guard (`runtimes/migration.py`) computes that result with it. These say
    what the agent and its CLI are and do (accounts, options, how it takes input); what reads the screen (rules,
    prompt, menu, approve, …) is a replacing file's own."""


SHIPPED = Shipped()
# What a session's command line and environment take from its runtime besides `binary`, its hooks' harness and its
# accounts: for the concierge always the shipped file's (`Runtime.for_concierge`).
CONCIERGE_LAUNCH = (
    "name_args", "name_options", "prompt_args", "resume", "option_values", "mcp_env", "mcp_env_merge", "server",
)  # fmt: skip
LABEL_CHARS = 40  # a runtime's label: longer, it is dropped (its name shows), logged


class RuntimeConfig(BaseModel):
    name: str
    # Its name as people read it ("Claude Code"): what the app and the agents' tools show. None: `name`.
    label: Annotated[str | None, SHIPPED] = Field(default=None, max_length=LABEL_CHARS)
    # Its mark: a single-colour SVG file beside this TOML ("claude.svg"), checked at load (`runtimes/icons.py`;
    # one that cannot be used is no mark, logged). An override leaving it out keeps the shipped file's mark.
    # A mark in the owner's marks folder (`read_marks`) wins over it.
    # None: the app's generic mark. Shipped: its file is read beside the shipped TOML, not the copy (`_load_dir`).
    icon: Annotated[str | None, SHIPPED] = None
    binary: str
    # What makes its CLI say its version, asked only where that decides something (`PermissionMode.gone_in`).
    version_args: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    hooks: str | None = None  # name of a hook integration, e.g. "claude-code"
    # An agent can connect to the team without reporting hook events. Its inline configuration
    # refers to the session token by environment variable, so it never contains credentials.
    mcp_env: Annotated[dict[str, str], SHIPPED, MERGE_TABLE] = Field(default_factory=dict)
    # Variables of `mcp_env` holding JSON that the session may already inherit (the owner's own), each with
    # the dotted path of the object whose entries muxtower's replace one by one ("mcp": its "muxtower"
    # server replaces theirs; their other servers and keys stay). Not named here: muxtower's value replaces.
    mcp_env_merge: Annotated[dict[str, str], SHIPPED, MERGE_TABLE] = Field(default_factory=dict)
    # The arguments that hand the agent its first prompt ("{prompt}" in them, as in `name_args`): one each, never
    # split again, so `["--prompt={prompt}"]` and `["-p", "{prompt}"]` both work. Empty: it goes last, after `--`,
    # which the runtime does not say it reads (logged at load, and said where a first prompt is given).
    prompt_args: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    account_home_env: Annotated[str | None, SHIPPED] = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    account_default_folder: Annotated[str | None, SHIPPED] = None
    auth_overrides: Annotated[list[str], SHIPPED, MERGE_SET] = Field(default_factory=list)
    # What a Claude Code session passes to the processes it starts (its provider, its gateway, its models), as
    # names or `*` patterns: not passed on to the tmux server or any agent when the daemon was started inside one
    # (`infra/tmux.py` `drop_provider_env`), and unset in a server that still has them. Never touched otherwise.
    inherited_provider_env: Annotated[list[str], SHIPPED, MERGE_SET] = Field(default_factory=list)
    login_command: Annotated[str | None, SHIPPED] = None
    login_check: Annotated[str | None, SHIPPED] = None
    # The subscription its logins are signed into, whose usage is read (`subscriptions/`: "claude", "codex");
    # None: no plan. An unknown one turns off that runtime's plan usage, logged (`subscriptions/wiring.py`).
    plan: Annotated[str | None, SHIPPED] = None

    # The permission mode a trigger's session starts in unless `triggers.start_mode` says (one of
    # `permission_modes`; another is dropped at load, logged). None: the launch default.
    trigger_start_mode: Annotated[str | None, SHIPPED] = None
    # How this runtime's CLI summarizes long replies, when `summaries.provider` names it: an adapter of
    # `summaries/cli.py` SUMMARIZERS ("claude-print", "codex-exec"); another is dropped at load, logged.
    summarizer: Annotated[str | None, SHIPPED] = None
    # What links its panes to its own files (session, transcript, name): an adapter of `agents/plugins.py`
    # PROCESS_PLUGINS ("claude", "codex"); another is dropped at load, logged. None: no such plugin.
    processes: Annotated[str | None, SHIPPED] = None
    # How its transcript files are read: a format of `sessions/transcript_formats.py` TRANSCRIPT_FORMATS
    # ("claude-jsonl", "codex-rollout"); another is dropped at load, logged. None: told by a file's name.
    # It travels with `processes`: the plugin finds a pane's transcript, this reads it (one without, warned).
    transcript: Annotated[str | None, SHIPPED] = None
    # How its sessions' token usage and context pressure are read (`tokens/spec.py`): a reader of its logs, the
    # model windows and API prices (an estimate), where it keeps its auto-compact window. None: none shown.
    usage: Annotated[UsageConfig | None, SHIPPED, MERGE_TABLE] = None
    # Whether, and how, it can host the concierge (`runtimes/concierge_config.py`). None: it cannot.
    concierge: Annotated[ConciergeConfig | None, SHIPPED, MERGE_TABLE] = None

    @property
    def display_label(self) -> str:
        """Its name as people read it: `label`, else `name`."""
        return self.label or self.name

    @field_validator(
        "label",
        "trigger_start_mode",
        "summarizer",
        "processes",
        "transcript",
        "rename_command",
        "clear_command",
        "login_command",
        "login_check",
        "account_home_env",
        "account_default_folder",
        "plan",
        mode="before",
    )
    @classmethod
    def empty_is_off(cls, value: object) -> object:
        """TOML has no null: "" turns off a shipped text field in an owner's runtime file."""
        return None if value == "" else value

    @model_validator(mode="after")
    def account_support(self) -> "RuntimeConfig":
        if any(
            (
                self.account_home_env,
                self.account_default_folder,
                self.auth_overrides,
                self.login_command,
                self.login_check,
            )
        ):
            if (
                not self.account_home_env
                or not self.account_default_folder
                or not self.login_command
                or self.login_check not in LOGIN_ADAPTERS
            ):
                raise ValueError(
                    "account support requires a home variable, default folder, login command and known login check"
                )
            if Path(self.account_default_folder).is_absolute() or ".." in Path(self.account_default_folder).parts:
                raise ValueError("account_default_folder must be relative to the user's home")
            if any(not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) for name in self.auth_overrides):
                raise ValueError("auth_overrides must contain environment variable names")
        if any(not re.fullmatch(r"[A-Za-z_*][A-Za-z0-9_*]*", name) for name in self.inherited_provider_env):
            raise ValueError("inherited_provider_env holds environment variable names, `*` allowed")
        return self

    default_state: AgentState = AgentState.UNKNOWN
    auto_approve_states: Annotated[list[AgentState], MERGE_SET] = Field(default_factory=list)
    # Seconds between typed text and the Enter that sends it. A TUI that takes quickly typed characters
    # for a paste (Codex) turns an Enter right behind them into a new line instead of sending.
    enter_delay: Annotated[float, SHIPPED] = Field(default=0.0, ge=0, le=2)
    # Fallback text typed before submitting an image-only message (when the agent's TUI detaches pasted image
    # paths into a separate attachment bar, leaving the prompt box empty so Enter would be ignored).
    image_only_text: Annotated[str | None, SHIPPED] = None
    # What follows the hangup when its pane closes (`StopConfig`); None: its defaults.
    stop: Annotated[StopConfig | None, SHIPPED, MERGE_TABLE] = None
    # How to tell that a typed message was sent, and send it again with one more Enter when it was not
    # (`SubmitConfig`). None: nothing is checked (as before 0.1.273).
    submit: Annotated[SubmitConfig | None, SHIPPED, MERGE_TABLE] = None
    # A hook that says "working" is believed until the screen has shown no sign of work, and its input box
    # (`prompt`, where it names one), for this many seconds (0: always). For an agent whose hooks do not report
    # every way a turn ends (Codex has no failure event; Claude Code's Stop does not come after an interrupt).
    busy_stale_seconds: Annotated[float, SHIPPED] = Field(default=0.0, ge=0)
    # The same while the box does not show (a view of its own that may hide work, a layout `prompt` misses, the
    # agent gone to a shell): longer, so a stuck "working" ends all the same. Unset: busy_stale_seconds.
    busy_stale_hidden_seconds: Annotated[float | None, SHIPPED] = Field(default=None, ge=0)

    @property
    def busy_stale_hidden(self) -> float:
        hidden = self.busy_stale_hidden_seconds
        return self.busy_stale_seconds if hidden is None else hidden

    # A message sent while one of its dialogs shows waits until it closes (typed in, it would answer it).
    hold_dialog_input: Annotated[StrictBool, SHIPPED] = True
    # muxtower may type its line that resumes a session into its pane once a usage limit is over: as one paste, as a
    # question may open at that moment. True only where it is known, and kept beside it in the file, which keys its
    # questions take, and that a paste is none of them; the line has none of those that would still count.
    resume_after_limit: Annotated[StrictBool, SHIPPED] = False
    # Its own command that retitles the conversation (Claude Code: `/rename <name>`): typed in, idle, when
    # the owner renames a session in muxtower (`sessions/titles.py`). None: it has no such command.
    rename_command: Annotated[str | None, SHIPPED] = None
    # Its own command that starts an empty conversation in the same process (Claude Code's /clear): what Fresh
    # start types (`sessions/fresh_start.py`). None: it has none, and Fresh start is not offered.
    clear_command: Annotated[str | None, SHIPPED] = None
    # The `source` its SessionStart hook gives for a conversation the clear command started (Claude Code: "clear"):
    # with a conversation id other than the one before, that is the clear taking effect. Never "compact" or "resume",
    # which go on a conversation. Empty: none is known, and Fresh start is not offered.
    cleared_sources: Annotated[list[str], SHIPPED, MERGE_SET] = Field(default_factory=list)
    # Only for a runtime with `[server]`: while its pane is linked, its slash commands are its terminal's, not its
    # server's. A slash command (`/compact`, one word after the slash, never a path: `slash/syntax.py`) is
    # typed into its terminal, not sent over the link (OpenCode's /compact, /new, /sessions are its TUI's), held
    # while it works as any message; the messages after it are typed too until its server shows activity (a
    # /new switches the TUI's session unseen). Unlinked, every message is typed anyway.
    slash_via_terminal: Annotated[StrictBool, SHIPPED] = False
    # Its prompt takes a message of several lines, pasted (`terminal/service.py`: tmux `paste-buffer -p`, which
    # turns each line feed into a carriage return), as one prompt: it turns on bracketed paste (mode 2004), so tmux
    # wraps the paste and its line breaks are no Enter. Only then is text from anyone but the owner checked for a
    # slash command by its start alone; otherwise every line's start (`sessions/shell_prefix.py`), as a later line
    # of a paste it does not take whole runs as a prompt of its own. Set where the agent was seen to turn it on.
    paste_is_one_prompt: Annotated[StrictBool, SHIPPED] = False
    # Its prompt runs a line that starts with `!` as a shell command (Claude Code): the app offers to put code in so.
    bang_commands: Annotated[StrictBool, SHIPPED] = False
    # What its prompt runs as a shell command when input starts with it ("!" in Claude Code, Codex and OpenCode,
    # as each one's docs say), outside its tools: no tool list, hook or permission rule sees it. muxtower refuses
    # text from anyone but the owner that would start a line with one (`sessions/shell_prefix.py`). Merged as a
    # set: an owner's file adds prefixes, never takes the shipped ones away.
    shell_prefixes: Annotated[list[str], SHIPPED, MERGE_SET] = Field(default_factory=list)

    @field_validator("shell_prefixes")
    @classmethod
    def _shell_prefixes(cls, value: list[str]) -> list[str]:
        if any(not p or len(p) > 8 or p != p.strip() or not p.isprintable() for p in value):
            raise ValueError("shell_prefixes are 1 to 8 printable characters, no surrounding whitespace")
        return value

    # The slash commands anyone but the owner may send its sessions (an agent's message, task or first prompt, a
    # trigger's, the Inbox's), each without its "/": text that starts with any other is refused
    # (`sessions/shell_prefix.py`; with `paste_is_one_prompt`, a later line that starts with "/" is prose). Only
    # those that change nothing outside the conversation: a skill or custom command can run shell commands as it
    # loads, and others change settings, permissions or sign-in. Merged as a set: an owner's file adds commands
    # (theirs to allow), never takes the shipped ones away.
    agent_slash_commands: Annotated[list[str], SHIPPED, MERGE_SET] = Field(default_factory=list)

    @field_validator("agent_slash_commands")
    @classmethod
    def _agent_slash_commands(cls, value: list[str]) -> list[str]:
        if any(not SLASH_NAME.fullmatch(c) for c in value):
            raise ValueError('agent_slash_commands are command words without their "/" (letters, digits, - _ :)')
        return value

    # ← at its empty prompt moves the conversation to the background (Claude Code 2.1.322+): the app asks first.
    left_backgrounds: Annotated[StrictBool, SHIPPED] = False
    # A pane of it also linked to a thread (`Session.remote_id`) is a thread of the agent's own shared server
    # (Codex): messages go to that thread whole, and archiving closes only the pane. Otherwise the link is
    # Remote Control, which would hand an owner's message over as another session's: the pane is typed into.
    side_fork: Annotated[str, SHIPPED] = ""
    linked_thread: Annotated[StrictBool, SHIPPED] = False
    # Where its conversation went on is looked up from its transcripts (Claude Code moves to a new file on
    # /clear, /compact or a resume), and the lookups kept (`recovery/resumable.py`).
    lookup_continued_transcript: Annotated[StrictBool, SHIPPED] = False
    # Continue in terminal resumes a Remote Control session's conversation with it (`continuing/`): exactly
    # one runtime may say so, else the feature is off, logged (`continuing.place.continuing_runtime`).
    continues_remote_control: Annotated[StrictBool, SHIPPED] = False
    # What stops its turn in its pane (POST /interrupt), sent as `[deny] send` is. Empty: it cannot be
    # interrupted from muxtower (`Capabilities.interrupt` false); no default in code.
    interrupt: Annotated[list[Step], SHIPPED, ATOMIC] = Field(default_factory=list)
    # Its agent serves an API muxtower links to, one link per pane (`ServerConfig`). An unknown protocol is
    # dropped at load, logged: the runtime then runs unlinked (its screen rules), as without one.
    server: Annotated[ServerConfig | None, SHIPPED, MERGE_TABLE] = None
    rules: Annotated[list[RuleConfig], MERGE_ORDERED_KEYED("name")] = Field(default_factory=list)
    # What kind of failure ended a turn, by the agent's own codes and words (`runtimes/errors.py`).
    errors: Annotated[ErrorsConfig, SHIPPED, MERGE_TABLE] = Field(default_factory=ErrorsConfig)
    # What runs once a folder is trusted, for a rule with `team_trust` (`TrustConfig`). The copy's own, as rules are.
    trust: Annotated[TrustConfig | None, MERGE_TABLE] = None
    # Starting it again after its machine restarted (`sessions/interrupted.py`): what resumes a conversation
    # (followed by its id), and which options take a value, to tell them from a first prompt (never resent).
    resume: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    option_values: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    # The name muxtower gives a session, handed to the agent as it starts ("{name}" in them), so its own
    # title (Claude Code's prompt box, claude.ai's Remote Control list) says the same; not when the
    # arguments already give one (`name_options`).
    name_args: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    name_options: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    # The agent's input box, as it shows at the bottom (a match starts at its first line). A dialog either
    # takes its place, or (`panel_rule`) sits right above it, framed by rule lines. While the box shows,
    # rules for a dialog see only that framed panel, or nothing: the words a dialog uses, quoted in a reply
    # or a diff above the box, do not make one.
    prompt: str | None = None
    # Where the input box and the conversation's last item are, by what their lines look like (`runtimes/layout.py`):
    # with it, that is how the box is found.
    layout: Annotated[LayoutConfig | None, MERGE_TABLE] = None
    # The edge of a side pane the agent draws beside its chat, one character ("│"): what is right of it is not read
    # (`runtimes/side_pane.py`). None: it draws none.
    side_pane_edge: Annotated[str | None, SHIPPED] = Field(default=None, min_length=1, max_length=1)
    panel_rule: str | None = None  # a line that frames the box and a panel above it, e.g. '^─{8,}\s*$'
    menu: Annotated[MenuConfig, MERGE_TABLE] = Field(default_factory=MenuConfig)
    context: Annotated[ContextConfig, MERGE_TABLE] = Field(default_factory=ContextConfig)
    suggestion: Annotated[SuggestionConfig | None, MERGE_TABLE] = None
    send_queued: Annotated[SendQueuedConfig | None, MERGE_TABLE] = None
    background_tasks: Annotated[BackgroundTasksConfig | None, MERGE_TABLE] = None
    approve: Annotated[ApproveConfig, MERGE_TABLE] = Field(default_factory=ApproveConfig)
    deny: Annotated[DenyConfig, MERGE_TABLE] = Field(default_factory=DenyConfig)
    panel: Annotated[PanelConfig, MERGE_TABLE] = Field(default_factory=PanelConfig)
    # A live interaction area at the bottom (`runtimes/interaction.py`): a footer of key hints, or a cursor on a list
    # of choices, is the agent waiting on the owner even where no rule knows the dialog. Its own table, not `[menu]`.
    interaction: Annotated[InteractionConfig, MERGE_TABLE] = Field(default_factory=InteractionConfig)
    # The permission modes it can be started in, least to most permissive (`sessions/launch.py`).
    permission_modes: Annotated[list[PermissionMode], MERGE_ORDERED_KEYED("id")] = Field(default_factory=list)
    # The model and effort a session can be started with, when the owner picks one (`sessions/launch.py`): the arguments
    # that give it ("{model}", "{effort}" in them), and the options that say it already (a bare name: a key of `-c`).
    model_args: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    model_options: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    models: Annotated[list[ModelOption], SHIPPED, MERGE_ORDERED_KEYED("id")] = Field(default_factory=list)
    effort_args: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    effort_options: Annotated[list[str], SHIPPED, ATOMIC] = Field(default_factory=list)
    effort_levels: Annotated[list[EffortOption], SHIPPED, MERGE_ORDERED_KEYED("id")] = Field(default_factory=list)


@dataclass
class Menu:
    options: list[Option]
    cursor: int  # index of the highlighted option
    end: int = -1  # the block's last line, in the lines it was read from (-1: not said)
    first: int = -1  # and its first
    opens: int = 0  # where the block starts, with the end of a choice above `first` that is off the screen
    goes_on: bool = False  # it says, right above or below, that it has more choices than these
    # The place of its first choice in the whole list, which keys a choice without a number: 1, or on from those hidden
    # above. None: choices are hidden and it is not said on which side, so no such key would be known to mean one.
    start: int | None = 1


@dataclass
class Classification:
    state: AgentState
    rule: str | None  # name of the matching rule, None when default_state applied
    menu: Menu | None = None
    # The rule that took longest to try, and its seconds: what shows a rule gone slow (`usage/`).
    slowest: tuple[str, float] | None = field(default=None, compare=False)
    # What a dialog asks about, read off it (`ContextConfig`): set only when a dialog's rule matched.
    tool_name: str | None = None
    detail: str | None = None
    kind: str | None = None  # the rule's `kind`
    sender: str | None = None
    takes_text: bool = False
    login: bool = False
    deliver_after: bool = False
    # The runtime names an input box (`prompt`) and it does not show at the bottom: the agent may be in a view of
    # its own (Claude Code's transcript, ctrl+o) that hides its work, so an idle screen is no sign it stopped.
    box_missing: bool = False
    # When the limit it shows lifts, read off the screen by the rule's `resets`: None when not said.
    resets_at: datetime | None = None
    # The input box shows at the bottom (True), does not (False), or the runtime names none (None): what tells the
    # merge with hooks that a prompt they reported is over (`sessions/live.py`).
    box_shown: bool | None = None
    # Its choices are the list the owner is on now: under the lowest cursor, numbered or with checkboxes, nothing but
    # its footer below (`Runtime._live_menu`). A list quoted in a reply or in output is not.
    live_choices: bool = False
    # It is a dialog whose choices are not all on the screen: none are given, and none may be read off it another way.
    cut: bool = False
    # It shows one choice of a list that goes on (a short pane): none are given either, but the owner's answers to a
    # question its hook told are still taken to it.
    goes_on: bool = False
    # A dialog whose opening line is not known to be on the screen (taller than the pane, or resized and not drawn
    # again): what it is about is not said then, which makes it no other dialog than one that says it (`asks`).
    part: bool = False
    # It shows below what can be the input box, in a runtime whose file does not say what a draft looks like: a dialog,
    # or a draft that quotes one (`Runtime._asked_below`). The owner is told, and nothing is pressed or typed there.
    unsure: bool = False
    # What it shows of what it asks about, and its question (without spaces, frames and the cursor): only to tell it
    # from another (`sessions/live.py`), never shown, and never taken for its detail.
    asks: tuple[str, str] | None = field(default=None, repr=False)
    # The text cursor shows and nothing that takes typing is up (`LayoutConfig.dialogs_hide_cursor`): what reads like a
    # dialog is in the owner's draft, and nothing on this screen is one to answer.
    quoted: bool = False

    @property
    def options(self) -> list[Option]:
        return self.menu.options if self.menu else []

    @property
    def more_choices(self) -> bool:
        """Its agent offers more than `options`: none could be given (`cut`), or the list says it goes on."""
        return self.cut or self.goes_on or (self.menu is not None and self.menu.goes_on)


@dataclass(frozen=True)
class Place:
    """Where the dialog at the bottom is. `whole`: from the line it opens with; else its live end alone, whose words
    tell which dialog it is, never what it is about."""

    shown: list[str]
    whole: bool
    menu: Menu | None  # its choices, when every one is on the screen
    cut: bool  # it has choices, or a footer, and they are not
    item: list[str] = field(default_factory=list)  # with `whole`: the conversation's item right above it
    # All that shows below the conversation's last item: a dialog the owner alone answers is told by its words there,
    # even when it is not known where it opens. One it only quotes reads as that dialog then, and nothing answers it.
    said: list[str] = field(default_factory=list)
    asks: tuple[str, str] | None = None  # `Classification.asks`
    own: list[str] = field(default_factory=list)  # `RuleConfig.own_words`; empty: it shows no whole list of its own
    # The first line that took a list away (`Runtime._whole`), and what would have been `own` with it: whole, up to that
    # line, and above it (a rule may want its dialog's footer last).
    unknown: tuple[str, list[list[str]]] | None = None
    goes_on: bool = False  # `Classification.goes_on`


NEW_HINTS_LOGGED = 50  # a runtime: no log grows with what screens say


def _shape(line: str) -> str:
    """A line of the screen as a log may say it: its plain words; what could be a name, a path or a secret is "…", and
    so is all that a rule across the pane says: a session's name."""
    if rule := re.match(r"([─▔╌])\1{7,}[ \t]*", line):
        return rule.group(1) * 3 + (" …" if line[rule.end() :] else "")
    if re.search(r"[ \t]─+[ \t]*$", line):  # the end of such a rule, whose name takes the whole pane
        return "…"
    words = [w if re.fullmatch(r"[^\w\s]+|[A-Za-z][a-z']{0,14}[,.:;?!]?", w) else "…" for w in line.split()]
    return " ".join(words)[:80]


def _from_one(menu: Menu) -> bool:
    """None is missing that is not said to be: numbered ones run from 1, one without a number is keyed by its place
    (`Menu.start`)."""
    return menu.start is not None and [o.key for o in menu.options] == [
        str(n) for n in range(menu.start, menu.start + len(menu.options))
    ]


class Row(Enum):
    """What the line between the two rules at the bottom is (`Runtime._choice_row`)."""

    BOX = "box"
    DIALOG = "dialog"
    UNSURE = "unsure"  # a choice's number, and nothing on the screen that tells a dialog's from a draft's


_NUMBERED = re.compile(r"^(\d+)\.\s+(.*)$")
_ARROWED_CHOICE = re.compile(r"[ \t]*[↑↓▲▼⬆⬇][ \t]*(?P<number>\d+)\.[ \t]")
_NUMBER_HEAD = re.compile(r"\d+\.[ \t]+")


_RULE_LINE = re.compile(r"^[ \t]*─{8,}[ \t]*$")


_BOX_TOP = re.compile(r"(?:^|(?<!\s)\s{2,})[┌╭]─")
_BOX_BOTTOM = re.compile(r"(?:^|(?<!\s)\s{2,})[└╰]─")
_BOX_EDGE = re.compile(r"(?:^|(?<!\s)\s{2,})[┌╭│└╰├]")
_NOTES = re.compile(r"^\s*Notes: press n to add notes\s*$")  # under a menu with previews: no choice


def left_of_preview(lines: list[str]) -> list[str]:
    """The lines without a preview box drawn to the right of a menu: Claude Code shows the focused option's
    mockup (AskUserQuestion's `preview`) in a frame beside its list, from the list's first line to the
    frame's bottom. Each line in that span keeps only what is left of the frame's edge; the "Notes" line
    under such a menu goes too."""
    out = list(lines)
    i = 0
    while i < len(out):
        top = _BOX_TOP.search(out[i])
        if top is None or len(out[i][: top.end()].rstrip("─")) < 8:  # a frame at the left edge: no side box
            i += 1
            continue
        bottom = next((j for j in range(i + 1, len(out)) if _BOX_BOTTOM.search(out[j])), None)
        if bottom is None:
            break
        span = range(i, bottom + 1)
        if not any((e := _BOX_EDGE.search(out[j])) and out[j][: e.start()].strip() for j in span):
            i = bottom + 1  # nothing beside it: a frame of its own, not a preview
            continue
        for j in span:
            edge = _BOX_EDGE.search(out[j])
            if edge is not None:
                out[j] = out[j][: edge.start()].rstrip()
        i = bottom + 1
    return [line for line in out if not _NOTES.match(line)]


_VALUE = re.compile(r"\S[ \t]{2,}(?=\S)")  # the gap between a setting's name and its value


def _notes(lines: list[str], block: range, cursor: int, column: int, is_choice: Callable[[int], bool]) -> set[int]:
    """The lines of a list of settings that are notes, not choices: where (nearly) every choice shows its value
    in one column ("Thinking mode        on"), a line in that list without one ("Thinking can't be turned off
    for this model") is a remark the list draws, which the cursor never lands on. Other lists have none."""
    values: dict[int, int | None] = {}
    for i in block:
        if is_choice(i):
            gap = _VALUE.search(lines[i], column)
            values[i] = gap.end() if gap else None
    columns = [c for c in values.values() if c is not None]
    if len(columns) < 3:
        return set()
    common = max(set(columns), key=columns.count)
    if columns.count(common) * 3 < len(values) * 2:
        return set()
    return {i for i, c in values.items() if c is None and i != cursor}


MOST_BACKGROUND_TASKS = 4  # told of one session: its line is one line
INTERACTION_RULE = "interaction"  # `matched_rule` of a dialog told by its live interaction area (`[interaction]`)
CHOSEN = "✔"  # marks the choice in effect (Claude Code's theme), next to the cursor or on its own


class Runtime:
    """A runtime with its screen rules compiled."""

    def __init__(
        self, config: RuntimeConfig, source: str, icon: Icon | None = None, origins: dict[str, str] | None = None
    ) -> None:
        self.config = config
        self.source = source
        self.icon = icon  # `config.icon`, read and checked
        # Where each rule comes from: "shipped", "user" or "shipped+user" (an overlay's, `runtimes/overlay.py`).
        whose = "user" if source.startswith("user:") else "shipped"
        self.origins = origins if origins is not None else {r.name: whose for r in config.rules}
        # The shipped runtime an owner's file changes (an overlay, or `replace = true`): its launch is the
        # concierge's (`for_concierge`). None: a shipped runtime, or a new one of the owner's.
        self.shipped: RuntimeConfig | None = None

        def one(field: str, pattern: str, flags: int = 0) -> ScreenPattern:
            return ScreenPattern(f"{config.name}: {field}", pattern, flags)

        def maybe(field: str, pattern: str | None, flags: int = 0) -> ScreenPattern | None:
            return one(field, pattern, flags) if pattern else None

        def each(field: str, patterns: list[str]) -> list[ScreenPattern]:
            return [one(f"{field}[{i}]", p) for i, p in enumerate(patterns)]

        self.rules = [(r, one(f"rule {r.name}", r.pattern, DOTALL)) for r in config.rules]
        self.senders = {r.name: one(f"rule {r.name} sender", r.sender, MULTILINE) for r in config.rules if r.sender}
        self.details = {r.name: each(f"rule {r.name} detail", r.detail) for r in config.rules if r.detail is not None}
        self.resets = {r.name: one(f"rule {r.name} resets", r.resets, MULTILINE) for r in config.rules if r.resets}
        self.titles = {r.name: one(f"rule {r.name} title", r.title) for r in config.rules if r.title}
        self.deliver_after = frozenset(r.name for r, _ in self.rules if r.deliver_after)
        self.trust_options = {
            r.name: one(f"rule {r.name} trust_option", r.trust_option) for r in config.rules if r.trust_option
        }
        self.repository_scopes = {
            r.name: one(f"rule {r.name} scope_repository", r.scope_repository, DOTALL)
            for r in config.rules
            if r.scope_repository
        }
        self.prompt = maybe("prompt", config.prompt, MULTILINE)
        self.has_dialogs = self.prompt is not None or any(r.state in APPROVABLE_STATES for r, _ in self.rules)
        self.panel_rule = maybe("panel_rule", config.panel_rule)
        self.prefer = {state: each(f"approve.prefer.{state}", ps) for state, ps in config.approve.prefer.items()}
        self.default = each("approve.default", config.approve.default)
        plan = config.approve.plan
        self.plan_choices: dict[PlanPick, list[ScreenPattern]] | None = (
            {"auto": each("approve.plan.auto", plan.auto), "manual": each("approve.plan.manual", plan.manual)}
            if plan
            else None
        )
        said = config.suggestion
        self.suggestion_line = one("suggestion.prompt_line", said.prompt_line) if said else None
        self.suggestion_style = one("suggestion.style", said.style) if said else None
        queued = config.send_queued
        self.queued_shown = one("send_queued.shown", queued.shown) if queued else None
        self.queued_box_empty = one("send_queued.box_empty", queued.box_empty) if queued else None
        bg = config.background_tasks
        self.background_task_patterns = each("background_tasks.lines", bg.lines) if bg else []
        self.helper_patterns = each("background_tasks.loose", bg.loose) if bg else []
        self.bar_mark = each("background_tasks.bar", [bg.bar]) if bg else []
        submit = config.submit
        self.submit_box = maybe("submit.box", submit.box, MULTILINE) if submit else None
        self._two_boxes_logged = False
        self.submit_image = maybe("submit.image", submit.image) if submit else None
        self.submit_pasted = maybe("submit.pasted", submit.pasted) if submit else None
        self.submit_placeholder = maybe("submit.placeholder", submit.placeholder) if submit else None
        self.submit_disabled = [one("submit.disabled", p) for p in submit.disabled] if submit else []
        context = config.context
        self.context_top = maybe("context.top", context.top)
        self.context_tool = maybe("context.tool", context.tool)
        self.context_stop = maybe("context.tool_stop", context.tool_stop)
        self.context_detail = each("context.detail", context.detail)
        self.not_choices = each("menu.not_choices", config.menu.not_choices)
        self.hidden_choices = each("menu.hidden_choices", config.menu.hidden_choices)
        self.checkboxes = each("menu.checkboxes", config.menu.checkboxes)
        self.free_text = each("menu.free_text", config.menu.free_text)
        self.choice_labels = {r.name: one(f"{r.name}.choice_label", _whole(r.choice_label))
                              for r in config.rules if r.choice_label is not None}  # fmt: skip
        self.layout = Layout(config.name, config.layout) if config.layout else None
        self.layout_patterns = self.layout.patterns() if self.layout else []  # for what walks the patterns
        self.errors = Errors(config.name, config.errors)
        lines = self.errors.goes_on
        waits = [p for p in (lines.pattern, lines.at) if p is not None] if lines else []
        self.error_patterns = [*self.errors.patterns.values(), *self.errors.resets.values(), *waits]
        self.interaction = Interaction(config.name, config.interaction)
        # Kept here too, so whatever walks a runtime's patterns (their timing test) finds them.
        self.interaction_patterns = [*self.interaction.hints, *self.interaction.not_footer, *self.interaction.chrome]
        # Tried right after the last rule that asks something, before the rules for work and errors.
        asking = [i for i, (r, _) in enumerate(self.rules) if r.state in APPROVABLE_STATES]
        self.interaction_at = asking[-1] + 1 if asking else 0
        # A footer under the box is a dialog's, so that is no box; not for a runtime whose dialogs show under it.
        self.footer_guard = self.interaction.declared and not any(r.below_prompt for r in config.rules)
        self._footer_guard_logged = False
        # Its input box stays drawn above a dialog of its own.
        self.draws_below = any(rule.below_prompt for rule in config.rules)
        self._unknown_logged: set[str] = set()  # rules
        self._lines_logged: set[str] = set()  # the lines they were logged for, as logged: one a rule at most
        self._hints_logged: set[str] = set()

    @property
    def name(self) -> str:
        return self.config.name

    @property
    def from_shipped(self) -> bool:
        """A shipped runtime, as shipped or under an owner's file (an overlay, `replace = true`); not one of the
        owner's own. Only such a runtime hosts the concierge unless the owner names another (`concierge/launch.py`)."""
        return self.source.startswith("builtin:") or self.shipped is not None

    @property
    def unrestricted_mode(self) -> str | None:
        """The mode its shipped file marks `unrestricted`; None once an owner's file starts that mode otherwise, and
        for a runtime of the owner's own."""
        shipped = self.shipped or (self.config if self.source.startswith("builtin:") else None)
        marked = next((m for m in shipped.permission_modes if m.unrestricted), None) if shipped else None
        if marked is None:
            return None
        return (
            marked.id
            if any(m.id == marked.id and m.args == marked.args for m in self.config.permission_modes)
            else None
        )

    def for_concierge(self) -> "Runtime":
        """This runtime as the concierge is started with it: what else goes on its command line or into its
        environment (`CONCIERGE_LAUNCH`) is the shipped file's, never an owner's file's, so nothing there undoes
        its confinement (its `[concierge]` args come before a first prompt and a resume, which would win)."""
        if self.shipped is None:
            return self
        pinned = self.config.model_copy(update={k: getattr(self.shipped, k) for k in CONCIERGE_LAUNCH})
        if pinned == self.config:
            return self
        runtime = Runtime(pinned, self.source, self.icon, self.origins)
        runtime.shipped = self.shipped
        return runtime

    def box_at(self, lines: list[str]) -> int | None | Unfinished:
        """The line the input box starts on, while it shows at the bottom; TIMED_OUT when that is not known."""
        span = self._box_span(lines)
        return span if span is None or span is TIMED_OUT else span[0]

    def chat_of(self, screen: str, width: int | None = None) -> tuple[str, int | None]:
        """The screen, with its colours or not, without the side pane beside the chat (`side_pane_edge`), and how wide
        the chat is drawn. Every reader of a whole screen starts with it."""
        edge = self.config.side_pane_edge
        return without_side_pane(screen, edge, width) if edge else (screen, width)

    @property
    def reads_goes_on(self) -> bool:
        """Whether its agent says on its screen that it waits for its usage limit and goes on by itself."""
        return self.errors.goes_on is not None

    def goes_on(self, screen: str, since: datetime, width: int | None = None) -> GoesOnSaid:
        """What a plain capture says of that, under the input box. `since` (aware): when its turn failed."""
        lines = self.chat_of(screen, width)[0].rstrip().splitlines()
        span = self._box_span(lines) if self.errors.goes_on else None
        if self.errors.goes_on is None or not isinstance(span, tuple):
            return GoesOnSaid(Lines.UNKNOWN)
        return self.errors.goes_on.read(lines[span[1] + 1 :], since)

    def _plain_box(self, lines: list[str]) -> list[str]:
        """For the patterns that know the input box as it is mostly drawn (`Layout.plain`)."""
        return self.layout.plain(lines) if self.layout is not None else lines

    def _box_span(self, lines: list[str]) -> tuple[int, int] | None | Unfinished:
        """The first and the last line of the `prompt` match, while the box shows at the bottom."""
        lines = self._plain_box(lines)
        if self.layout is not None and not self.draws_below:
            guard = self._guards_footer(lines)  # before the box: out of time here, it is not known there
            span = self.layout.box(lines, any_text=self.footer_guard)
            if isinstance(span, tuple) and guard and self._footer_under_box(lines[span[1] + 1 :]):
                return None  # a cursor row between two rules of a dialog, with the dialog's footer under it
            if isinstance(span, tuple) and self._choice_row(lines) is not Row.BOX:
                return None
            return span
        # One that stays drawn over a dialog or a queue can be anywhere on the screen.
        span = self._prompt_span(lines, 0) if self.draws_below else self._lowest_prompt(lines)
        if isinstance(span, tuple) and self.footer_guard and self._footer_under_box(lines[span[1] + 1 :]):
            return None  # a cursor row between two rules of a dialog, with the dialog's footer under it
        return span

    def _prompt_span(self, lines: list[str], start: int) -> tuple[int, int] | None | Unfinished:
        """The first and the last line of the first `prompt` match from line `start` on."""
        found = self.prompt.search("\n".join(lines[start:])) if self.prompt else None
        if found is None or found is TIMED_OUT:
            return found
        first = start + found.string.count("\n", 0, found.start())
        return first, first + found.group().count("\n")

    def _lowest_prompt(self, lines: list[str]) -> tuple[int, int] | None | Unfinished:
        """The lowest `prompt` match on the whole screen: an earlier message can look like the input box. One that is a
        cursor on a choice only when there is no other."""
        lowest: tuple[int, int] | None = None
        choice: tuple[int, int] | None = None
        start = 0
        while start < len(lines):
            span = self._prompt_span(lines, start)
            if span is TIMED_OUT:
                return TIMED_OUT
            if span is None:
                break
            if self._is_choice(lines[span[0]]):
                choice = span
            else:
                lowest = span
            start = span[0] + 1
        return lowest or choice

    @property
    def draft_unknown(self) -> bool:
        """Its file says how its input box looks and what a dialog says, but has no `[layout]`: what shows below the box
        can be a dialog, or a draft that quotes one."""
        asks = any(rule.state in APPROVABLE_STATES or rule.kind == PANEL for rule in self.config.rules)
        return self.layout is None and self.prompt is not None and asks

    def _asked_below(
        self, lines: list[str], now: datetime | None = None, width: int | None = None
    ) -> Classification | None:
        """The dialog, or the draft that quotes it, below the lowest line that can be the input box (`draft_unknown`):
        told, but with no choices, and `unsure`. None: nothing below it asks."""
        if not self.draft_unknown:
            return None
        asks = [r for r in self.config.rules if r.state in APPROVABLE_STATES or r.kind == PANEL and r.replaces_prompt]
        names = {INTERACTION_RULE, *(rule.name for rule in asks)}
        if asked := self._asks_under(lines, self._lowest_prompt(lines), names, now, width):
            return asked
        # A dialog that shows under the input box is looked for below the first line like one, as its rule is.
        under = {rule.name for rule in asks if rule.below_prompt}
        return self._asks_under(lines, self._prompt_span(lines, 0), under, now, width) if under else None

    def _asks_under(
        self,
        lines: list[str],
        span: tuple[int, int] | None | Unfinished,
        rules: set[str],
        now: datetime | None,
        width: int | None,
    ) -> Classification | None:
        """What one of the `rules` finds below the lines of `span`, what can be the input box."""
        if not isinstance(span, tuple) or self._is_choice(lines[span[0]]):
            return None
        last = span[1]
        found, offset = self._submit_match(lines)
        typed = self._typed_of(found, offset)
        if found is not None and found is not TIMED_OUT and typed and not self._is_choice(lines[typed[1]]):
            # All its `[submit] box` says is typed there is the draft's.
            last = max(last, offset + found.string.count("\n", 0, found.end()))
        below = lines[last + 1 :]
        if not any(line.strip() for line in below):
            return None
        asked = self._classified("\n".join(below), below, now, width, below=rules)
        if asked.rule is None:
            return None
        return Classification(
            asked.state,
            asked.rule,
            None,
            asked.slowest,
            asked.tool_name,
            asked.detail,
            asked.kind,
            box_missing=True,
            cut=True,
            unsure=True,
        )

    def dialog_lines(
        self, lines: list[str], box: int | None | Unfinished, with_frame: bool = False, width: int | None = None
    ) -> list[str] | None:
        """Where a dialog can be: the whole screen while no input box shows at the bottom; else only the panel
        framed right above the box (`panel_rule`), or nowhere (None). Nowhere too while it is not known
        whether the box shows: the words of a dialog quoted above it would be taken for one. `with_frame` keeps
        the panel's frame line (a menu's width, which tells a split word in a wrapped label, is read off it).
        Never the conversation above the box: a past prompt echoed there ("❯ " and its wrapped lines,
        indented) lines up like a list of choices."""
        if box is TIMED_OUT:
            return None
        top = self._panel_top(lines, box)
        if box is None:
            # A tall draft can start above the prompt window. A composer match or timeout
            # rules out reading the draft as a dialog, even on a fresh approval capture.
            where = self._unframed_dialog(lines, width)
            return None if where is None else self._footer_joined(where)
        return self._footer_joined(lines[top:box])[0 if with_frame else 1 :] if top is not None else None

    def _footer_joined(self, lines: list[str]) -> list[str]:
        return self.interaction.joined(lines, self._is_rule)

    def _is_rule(self, line: str) -> bool:
        """A line across the pane, as its dialogs draw them."""
        return self.layout is not None and self.layout.is_dialog_line(line)

    def _without_name(self, lines: list[str], width: int | None) -> list[str]:
        """`lines` without the rule a named session's dialog closes with (`[layout] named_end`), as one of a session
        with no name shows."""
        if self.layout is None or len(lines) < 2 or not self.layout.is_named_end(lines[-1], width):
            return lines
        rest = self._footer_joined(lines[:-1])
        return rest if self.interaction.is_footer(rest[-1]) or self.interaction.new_hints(rest[-1]) else lines

    def _unframed_dialog(self, lines: list[str], width: int | None) -> list[str] | None:
        lines = self._plain_box(self._without_name(lines, width))
        if not self.reads_box:
            return lines
        where = self._undrafted(lines)
        return None if self.layout is not None and self.layout.out_of_time else where

    def _undrafted(self, lines: list[str]) -> list[str] | None:
        """`lines`, or the end of them, where a dialog can be: none of it is a draft. None: nowhere, or not known."""
        if self._choice_row(lines) is not Row.BOX:
            return lines
        message = self._draft_at(lines)
        if message is TIMED_OUT:
            return None
        if self.layout is not None and self.layout.is_open(lines, self._is_choice):
            return None
        if self.layout is not None and (edge := self.layout.cut_box_edge(lines)) is not None:
            return lines[edge:]  # a dialog can open with that line; what is above it is never offered
        if self.layout is not None and self.layout.ends_in_dialog(lines):
            return lines
        if isinstance(message, int):
            top = self._under_said(lines, message)
            return None if top is None else lines[top:]
        if self.prompt is None:
            return lines
        # A quoted cursor can break the box's grammar, or the opener can be off the screen.
        # Look for prompt evidence throughout the visible capture.
        prompt = self.prompt.search("\n".join(lines))
        if prompt is None:
            return lines
        if prompt is TIMED_OUT:
            return None
        if self.footer_guard:
            end = prompt.string.count("\n", 0, prompt.end())
            if self._footer_under_box(lines[end + 1 :]):
                return lines  # a cursor row between two rules of a dialog, the dialog's footer under it
        if (top := self._under_said(lines, prompt.string.count("\n", 0, prompt.end()))) is not None:
            return lines[top:]
        # Only consider a new block after separate flush-left output. A footer
        # below a draft must never make its quoted choices eligible again.
        menu = self.config.menu
        cursors = (menu.cursor, *menu.other_cursors)
        first = prompt.string.count("\n", 0, prompt.end())
        for i in range(len(lines) - 2, first, -1):
            line = lines[i]
            if not line or line[0].isspace() or line.startswith(cursors):
                continue
            if lines[i - 1].strip() or lines[i + 1].strip() or not any(c.isalnum() for c in line):
                continue
            tail = lines[i + 2 :]
            return tail if self.prompt.search("\n".join(tail)) is None else None
        return None

    def _ends_a_draft(self, lines: list[str]) -> bool:
        """Whether what shows is the end of a draft, the top of its box above the screen (`Layout.cut_box_edge`): no
        dialog opens below the box's edge."""
        if self.layout is None or self.layout.cut_box_edge(lines) is None:
            return False
        return self.classify("\n".join(lines)).state not in APPROVABLE_STATES

    def _quoting_draft(self, lines: list[str]) -> bool:
        """Whether the dialog rules find a draft (`_undrafted`) in a box that is not read for what it quotes: from the
        line the box opens with, all is the draft's, down to the last. For a box with no edge under it (`closing`);
        one that has an edge is read by that."""
        if self.layout is None or self.layout.closing is not None or not self.reads_box:
            return False
        lines = self._plain_box(lines)
        opens = [at for at, line in enumerate(lines) if self.layout.opens_box(line)]
        if not opens or any(self.layout.is_item(line) for line in lines[opens[-1] + 1 :]):
            return False  # what is under a message sent is no draft
        draft = self._undrafted(lines) is None
        return draft and not self.layout.out_of_time and not (self.prompt is not None and self.prompt.resting)

    def _only_footer_known(self, lines: list[str]) -> bool:
        """Whether all that shows of a dialog below what can be a cut box (`Layout.cut_box_edge`) is a footer: what it
        offers, if it is a dialog's, is above, where a draft can be."""
        edge = self.layout.cut_box_edge(lines) if self.layout is not None else None
        if edge is None or isinstance(self.box_at(lines), int):
            return False
        below = [line for line in self._footer_joined(lines[edge + 1 :]) if line.strip()]
        return bool(below) and all(self.interaction.is_footer(line) for line in below)

    def _draft_at(self, lines: list[str]) -> int | None | Unfinished:
        """The line the draft in the input box starts on, whatever it says, a dialog's words too."""
        if self.layout is not None and self.layout.typed is not None and self.layout.is_scrolled(lines):
            return self.layout.block(lines)  # no dialog has its rules
        found, offset = self._box_match(lines)
        if found is TIMED_OUT:
            return TIMED_OUT
        typed = self._typed_of(found, offset)
        if typed is None:
            return None
        if self.draws_below and self.layout is not None:
            # Its box stays drawn over a dialog: an empty one hides none of it, nor is a cursor on a choice one, or a
            # message with what is drawn from the pane's left edge under it.
            flush = any(line.strip() and not line[0].isspace() for line in typed[0].split("\n")[1:])
            if flush or not typed[0].strip() or not self.layout.opens_box(lines[typed[1]]):
                return None
        return typed[1]

    def _under_said(self, lines: list[str], message: int) -> int | None:
        """The line a dialog opens with, below what the agent said after the message on line `message`: that is no draft
        then, whose other lines are indented. However wide that line is: a pane being resized shows it so too."""
        if self.layout is None:
            return None
        said = [at for at in range(message + 1, len(lines)) if self.layout.is_item(lines[at])]
        said = [at for at in said if not self._is_choice(lines[at])]
        if not said:
            return None
        return next((at for at in range(said[-1] + 1, len(lines)) if self.layout.is_dialog_line(lines[at])), None)

    def _panel_top(self, lines: list[str], box: int | None | Unfinished) -> int | None:
        """The rule line that frames the panel right above the input box, while the box shows: the nearest one, however
        far up. None when an item of the conversation starts below it: what is there is said, not asked."""
        if not isinstance(box, int) or self.panel_rule is None:
            return None
        for at in range(box - 1, -1, -1):
            found = self.panel_rule.match(lines[at])
            if found is TIMED_OUT or self._starts_item(lines, at):
                return None
            if found is not None:
                return at
        return None

    def _starts_item(self, lines: list[str], at: int) -> bool:
        """An item of the conversation starts on line `at`. One with a list's cursor is an echoed message, or a choice
        drawn at the pane's edge: told apart as `_is_message` does."""
        line = lines[at]
        if self.layout is None or not self.layout.is_item(line):
            return False
        cursors = (self.config.menu.cursor, *self.config.menu.other_cursors)
        return self._is_message(lines, at) if line.startswith(cursors) else True

    def classify(
        self, screen: str, now: datetime | None = None, width: int | None = None, cursor: bool | None = None
    ) -> Classification:
        """What the screen shows; `now` (aware; None: the clock) places a reset time the screen gives; `width`: how
        many cells wide its pane was as it was read (None: not known, and then neither is where a dialog opens);
        `cursor`: whether the text cursor showed in it (None: not known)."""
        screen, width = self.chat_of(screen, width)
        lines = self._plain_box(screen.rstrip().splitlines())
        quoted = cursor is True and self.layout is not None and self.layout.only_typed(lines)
        classification = self._classified(screen, lines, now, width, quoted)
        classification.quoted = quoted and not classification.takes_text
        classification.box_shown = (
            None if self.prompt is None and self.layout is None else not classification.box_missing
        )
        rule = next((r for r in self.config.rules if r.name == classification.rule), None)
        under_box = rule is not None and rule.below_prompt
        unsure = self._row_unsure(lines) or self._only_footer_known(lines)
        if not under_box and isinstance(box := self.box_at(lines), int):
            unsure = unsure or self._panel_unsure(box) or self.cannot_name(classification.rule)
        if classification.state in APPROVABLE_STATES and unsure:
            classification.menu, classification.cut = None, True
        classification.live_choices = self._choices_live(lines, classification, width)
        return classification

    def _choices_live(self, lines: list[str], found: Classification, width: int | None) -> bool:
        if found.state not in APPROVABLE_STATES or found.menu is None:
            return False
        dialog = self.dialog_lines(lines, self.box_at(lines), width=width)
        live = self._live_menu(left_of_preview(dialog)) if dialog else None
        return live is not None and live.options == found.menu.options

    def _classified(
        self,
        screen: str,
        lines: list[str],
        now: datetime | None,
        width: int | None,
        quoted: bool = False,
        below: set[str] | None = None,
    ) -> Classification:
        """`lines`: the screen's, its input box as `Layout.plain` draws it. `quoted`: it shows no dialog, whatever its
        words, but one that takes a typed answer (`Classification.quoted`). `below`: only those under what can be the
        input box (`_asked_below`), read by these rules, its choices not read."""
        if below is None and (unsure := self._asked_below(lines, now, width)) is not None:
            return unsure
        span = None if below is not None else self._box_span(lines)
        box = span if span is None or span is TIMED_OUT else span[0]
        under = lines[span[1] + 1 :] if isinstance(span, tuple) else None  # what shows below the box's opening
        framed_dialog = self._footer_joined(lines) if below is not None else self.dialog_lines(lines, box, width=width)
        above = lines[:box] if isinstance(box, int) else lines
        read = self.layout.read(lines) if self.layout else None
        missing = read.composer is None if read else self.prompt is not None and not isinstance(box, int)
        with_frame = framed_dialog if below is not None else self.dialog_lines(lines, box, with_frame=True, width=width)
        place = self._place(with_frame, width) if with_frame else None
        interacts = not quoted and (below is None or INTERACTION_RULE in below)
        slowest: tuple[str, float] | None = None
        for index, (rule, pattern) in enumerate(self.rules):
            if quoted and rule.state in APPROVABLE_STATES and not rule.takes_text:
                continue
            if (
                index == self.interaction_at
                and interacts
                and (live := self._interaction(screen, framed_dialog, missing))
            ):
                return live
            if rule.replaces_prompt and box is not None:
                continue
            if below is not None and rule.name not in below:
                continue
            dialog = under if rule.below_prompt and below is None else framed_dialog
            seen = dialog if rule.state in APPROVABLE_STATES else above if rule.above_prompt else lines
            here = self._titled(rule, with_frame, place) if rule.dialog else None
            if rule.dialog:
                # The owner alone answers these, or their own words name who sent them: told wherever they are said.
                by_words = (
                    rule.state == AgentState.NEEDS_TRUST or rule.takes_text or rule.login or rule.title or rule.sender
                )
                seen = None if here is None else here.said if by_words else here.shown
                if rule.login and here is not None and not here.whole and with_frame:
                    # With the line its item starts on, when one is above: words under it can be a reply's.
                    seen = left_of_preview(with_frame)[-len(here.said) - 1 :]
                if rule.own_words and here is not None:
                    if here.unknown is not None:
                        self._log_unknown(rule.name, pattern, here.unknown)
                    seen = here.own or None
            if rule.since_last_item:
                start = self.layout.last_item_at(lines) if self.layout else len(lines)
                seen = seen[start:] if seen is not None else None
            if rule.last_item:
                seen = read.last_item if read else None
            if rule.status_bar:
                seen = read.status if read else None
            if seen is None:
                continue
            started = time.perf_counter()
            found = pattern.search("\n".join(seen))
            took = time.perf_counter() - started
            if slowest is None or took > slowest[1]:
                slowest = (rule.name, took)
            if here is not None and here is not place and here.whole and (not found or here.menu is None):
                self._log_lost(rule.name, here)  # its own by its title, whatever the screen is then read as
            if found:
                # Choices only for a rule that asks something: an error, idle or busy screen carries none.
                asks = rule.state in APPROVABLE_STATES and not rule.takes_text and rule.kind != PANEL
                reads_menu = asks and below is None
                menu = None
                if reads_menu and here is not None:
                    menu = here.menu
                    if menu is None:
                        self._log_lost(rule.name, here)
                elif rule.choices_unknown:
                    menu = None
                elif reads_menu:
                    if self.config.menu.rule_only or rule.choice_label is not None:
                        rows = found.groupdict().get("choices")
                        if rows and dialog is not None:
                            asked = len(dialog) - 1 - found.string.count("\n", found.start())
                            menu = self._captured_menu(
                                dialog, asked, rows.splitlines(), self.choice_labels.get(rule.name), width
                            )
                            if menu is None:
                                continue
                    else:
                        menu = self.parse_menu(screen, rule.menu_notes, known=True)
                resets_at = self._resets_at(rule, found.group(), now)
                if rule.state in APPROVABLE_STATES and dialog is not None:
                    if rule.takes_text or rule.login:
                        # A text field can echo credentials. Its contents are never dialog detail.
                        return Classification(
                            rule.state,
                            rule.name,
                            menu,
                            slowest,
                            kind=rule.kind or (DIALOG if rule.takes_text else None),
                            takes_text=rule.takes_text,
                            login=rule.login,
                            box_missing=missing,
                        )
                    # A panel is read with the rule that frames it, as a dialog that took the whole screen is.
                    top = None if rule.below_prompt else self._panel_top(lines, box)
                    framed = lines[top:box] if top is not None and isinstance(box, int) else dialog
                    if self.config.menu.rule_only and menu is not None:
                        framed = found.group().splitlines()
                    if here is None:
                        tool, detail = self.context_of(framed, self.details.get(rule.name))
                    else:
                        tool, detail = self._about(here, self.details.get(rule.name))
                    # Told from another the same way, whether or not its rule is read there yet.
                    whose = here if here is not None or rule.below_prompt else place
                    sender = None
                    if (said := self.senders.get(rule.name)) and (
                        who := said.search("\n".join(here.shown if here else dialog))
                    ):
                        sender = who.group(1).strip() or None
                    return Classification(
                        rule.state,
                        rule.name,
                        menu,
                        slowest,
                        tool,
                        detail,
                        rule.kind,
                        sender,
                        deliver_after=rule.deliver_after and not (here is not None and here.cut),
                        cut=rule.choices_unknown or (here is not None and here.cut),
                        goes_on=here is not None and here.goes_on,
                        part=whose is not None and not whose.whole,
                        asks=whose.asks if whose is not None else None,
                        box_missing=missing,
                        resets_at=resets_at,
                    )
                detail = None
                if rule.state == AgentState.ERROR and rule.name in self.details:  # what the error says, its own way
                    detail = self.context_of(found.group().splitlines(), self.details[rule.name])[1]
                elif rule.state == AgentState.ERROR and (words := found.groupdict().get("detail")):
                    detail = truncate(" ".join(words.split()))  # as said, not as wrapped
                return Classification(
                    rule.state,
                    rule.name,
                    menu,
                    slowest,
                    detail=detail,
                    kind=rule.kind,
                    box_missing=missing,
                    resets_at=resets_at,
                )
        last = self.interaction_at >= len(self.rules) and interacts
        if last and (live := self._interaction(screen, framed_dialog, missing)):
            return live
        return Classification(self.config.default_state, None, None, slowest, box_missing=missing)

    def _is_choice(self, line: str) -> bool:
        """A cursor on a choice of a list, not an echoed message."""
        text = line.lstrip()
        for cursor in (self.config.menu.cursor, *self.config.menu.other_cursors):
            if text.startswith(cursor):
                said = text[len(cursor) :].strip()
                return _NUMBERED.match(said) is not None or self._checkbox(said) is not None
        return False

    def _place(self, dialog: list[str], width: int | None) -> Place | None:
        """Where the dialog at the bottom of `dialog` (where one can be) is; None: the runtime does not say how one
        opens."""
        if self.layout is None or self.layout.dialog is None:
            return None
        shown = left_of_preview(dialog)
        menu = self._own_menu(shown)
        lost: Menu | None = None
        if menu is not None and (unknown := self._unknown_under(shown, menu)) is not None:
            menu, lost = None, menu  # a list with more under it: quoted, or drawn with a line not known yet
        # A line across the pane under its choices is one the dialog draws, not where it opens.
        before = shown if menu is None else shown[: menu.first]
        top = self.layout.dialog_top(before, width, self._is_choice)
        if top is not None:
            return self._whole(shown[top:], self.layout.item_above(shown, top))
        said = self.layout.under_items(shown, self._is_choice)
        if menu is not None:
            asked = self._question_at(shown, menu)
            there = asked is not None and _from_one(menu)
            asks = self._asks(shown, len(shown) - len(said), menu)
            own = self._own_words(shown, menu) if there else []
            return Place(shown[asked or 0 :], False, menu if there else None, not there, said=said, asks=asks, own=own)
        if lost is not None and lost.first >= len(shown) - len(said):
            # Below the last item, with no input box: a dialog all the same, whose choices are not offered.
            asked = self._question_at(shown, lost)
            asks = self._asks(shown, len(shown) - len(said), lost)
            return Place(shown[asked or 0 :], False, None, True, said=said, asks=asks, unknown=unknown)
        end = len(shown)
        while end > 0 and (not shown[end - 1].strip() or self.interaction.is_chrome(shown[end - 1])):
            end -= 1
        start = end
        while start > 0 and shown[start - 1].strip():
            start -= 1
            if self._is_item(shown[start]):  # the conversation's own words, and no dialog's
                start = end
                break
        asks = (self._words(said), "")
        return Place(shown[start:], False, None, True, said=said, asks=asks)

    def _nothing_after(self, lines: list[str]) -> bool:
        """Only blank lines, chrome, lines across the pane and one footer (on one row: `Interaction.joined`)."""
        rows = [line for line in lines if line.strip() and not self.interaction.is_chrome(line)]
        rows = [line for line in rows if not self._is_rule(line)]
        return not rows or (len(rows) == 1 and self.interaction.is_footer(rows[0]))

    def _whole(self, lines: list[str], item: list[str]) -> Place:
        """A dialog from the line it opens with: every list in it is its own or quoted above its own."""
        shown = left_of_preview(lines)
        menu = self._own_menu(shown)
        asks = (self._words(lines), "") if menu is None else self._asks(shown, 0, menu)
        unknown: tuple[str, list[list[str]]] | None = None
        if menu is not None:
            unknown = self._unknown_under(shown, menu)
            if unknown is not None:
                menu = None  # quoted: the dialog goes on under it
        goes_on = menu is None and self._ends_with_an_arrow(shown)
        if goes_on:
            unknown = None  # no line to name in `under_choices`: a choice of its own
        goes_on = goes_on or (menu is None and unknown is None and self._shows_one_of_more(shown))
        cut = menu is not None and not _from_one(menu)
        own = [] if menu is None or cut else self._own_words(shown, menu)
        return Place(lines, True, None if cut else menu, cut, item, lines, asks, own, unknown, goes_on)

    def _shows_one_of_more(self, lines: list[str]) -> bool:
        """The lowest cursor is on a numbered choice alone, and right next to it a line says the list goes on, or is
        the next choice, drawn with a scroll arrow ("  ↓ 2. No": the last one a short pane shows)."""
        at = next((i for i in range(len(lines) - 1, -1, -1) if self._is_choice(lines[i])), None)
        if at is None:
            return False
        text = lines[at].lstrip()
        cursor = next(c for c in (self.config.menu.cursor, *self.config.menu.other_cursors) if text.startswith(c))
        menu = self._menu_at(lines, at, cursor)
        if menu is None or len(menu.options) != 1:
            return False
        beside = [lines[i] for i in (menu.first - 1, menu.end + 1) if 0 <= i < len(lines)]
        return menu.goes_on or any(_ARROWED_CHOICE.match(line) for line in beside)

    def _ends_with_an_arrow(self, lines: list[str]) -> bool:
        """The last choice a numbered list shows has a scroll arrow ("  ↓ 3. No"), and only what its dialog draws is
        under it: no such list is read, as more of it is out of sight."""
        menu = self._own_menu(lines)
        if menu is None or menu.end + 1 >= len(lines):
            return False
        arrowed = _ARROWED_CHOICE.match(lines[menu.end + 1])
        if arrowed is None or not menu.options[-1].key.isdecimal():
            return False
        number = arrowed.group("number")
        end, column = menu.end + 1, arrowed.start("number")
        while end + 1 < len(lines) and lines[end + 1][: column + 1].isspace() and lines[end + 1].strip():
            end += 1  # its label wrapped, or its description
        follows = int(number) == int(menu.options[-1].key) + 1
        return follows and self._unknown_under(lines, replace(menu, end=end, goes_on=True)) is None

    def _unknown_under(self, lines: list[str], menu: Menu) -> tuple[str, list[list[str]]] | None:
        """`Place.unknown`: None when nothing is under a list but what its dialog draws there."""
        after = lines[menu.end + 1 :]
        if menu.goes_on and after and self._hidden(after[0]) is not None:
            after = after[1:]
        under = self.interaction.without_own(after)
        if self._nothing_after(under):
            return None
        rows = [line for line in under if line.strip() and not self.interaction.is_chrome(line)]
        rows = [line for line in rows if not self._is_rule(line)]
        if len(rows) == 1 and (new := self.interaction.new_hints(rows[0])):
            self._log_new_hints(new)
            return None
        # Up to each line in turn, its footer on one row: a wrapped one's second row is not what is unknown.
        widest, last = max(map(_cells, lines)), len(under) - 1
        upto = (self.interaction.joined(under[: n + 1], self._is_rule, widest) for n in range(last))
        at = next((n for n, shown in enumerate(upto) if not self._nothing_after(shown)), last)
        end = lines.index(under[at], len(lines) - len(after))
        return under[at].strip(), [self._own_words(shown, menu) for shown in (lines, lines[: end + 1], lines[:end])]

    def _own_words(self, lines: list[str], menu: Menu) -> list[str]:
        """From the question right above a list to the end; a list quoted right above that question is no part of it."""
        at = self._question_at(lines, menu)
        if at is None:
            return lines[menu.first :]
        for n in range(menu.first - 1, at - 1, -1):
            text = lines[n].strip().lstrip("".join((self.config.menu.cursor, *self.config.menu.other_cursors)))
            if _NUMBERED.match(text.strip()):
                return lines[n + 1 :]
        return lines[at:]

    def _log_new_hints(self, hints: list[str]) -> None:
        """Each once: a new version of the agent draws it, and `hints` could name it."""
        for hint in hints:
            if hint in self._hints_logged or len(self._hints_logged) >= NEW_HINTS_LOGGED:
                continue
            self._hints_logged.add(hint)
            keys, _, does = hint.partition(" to ")
            logger.warning("runtime %s: a hint not known yet in a footer: %s to %s", self.name, keys, _shape(does))

    def _log_unknown(self, rule: str, pattern: ScreenPattern, unknown: tuple[str, list[list[str]]]) -> None:
        """Once per rule: a line not known under a list that this rule would take for its dialog's own. A new version of
        the agent may draw it, and the choices are not offered until `under_choices` names it."""
        line, own = unknown
        if rule in self._unknown_logged or not any(pattern.search("\n".join(words)) for words in own):
            return
        self._warn_unknown(rule, line)

    def _log_lost(self, rule: str, here: Place) -> None:
        """Once per rule, for a rule whose dialog is not told by `own_words`: the line under its list that took its
        choices, or the dialog itself, away. Not one another rule logged: a screen is tried by several."""
        line = here.unknown[0] if here.unknown is not None else None
        if line is None and here.menu is not None:  # read as the end of a wrapped footer
            last = next((i for i in range(len(here.shown) - 1, here.menu.end, -1) if here.shown[i].strip()), None)
            if last is not None and not self.interaction.is_footer(here.shown[last]):
                line = None if self.interaction.is_chrome(here.shown[last]) else here.shown[last].strip()
        if line is not None and rule not in self._unknown_logged and _shape(line) not in self._lines_logged:
            self._warn_unknown(rule, line)

    def _warn_unknown(self, rule: str, line: str) -> None:
        self._unknown_logged.add(rule)
        self._lines_logged.add(_shape(line))
        logger.warning("runtime %s: rule %s: no choices, for a line under them: %s", self.name, rule, _shape(line))

    @staticmethod
    def _question_at(lines: list[str], menu: Menu) -> int | None:
        """The first line of the question right above a list; None when nothing is above it."""
        at = menu.first - 1
        while at >= 0 and not lines[at].strip():
            at -= 1
        while at > 0 and any(c.isalnum() for c in lines[at - 1]):
            at -= 1
        return at if at >= 0 else None

    def _asks(self, lines: list[str], start: int, menu: Menu) -> tuple[str, str]:
        """What a dialog that starts on line `start` asks about, then its question: two prompts of one kind differ only
        in the first. Never what is under its choices: hints change with the width."""
        at = self._question_at(lines, menu)
        at = menu.first if at is None else max(at, start)
        return self._words(lines[start:at]), self._words(lines[at : menu.first])

    def _words(self, lines: list[str]) -> str:
        cursors = (self.config.menu.cursor, *self.config.menu.other_cursors)
        kept = "".join("".join(line.split()) for line in lines if not self.interaction.is_chrome(line))
        return kept.translate(dict.fromkeys(map(ord, "─▔╌│" + "".join(cursors))))

    def _own_menu(self, lines: list[str]) -> Menu | None:
        """The lowest list with a cursor on it."""
        for cursor in (self.config.menu.cursor, *self.config.menu.other_cursors):
            for at in range(len(lines) - 1, -1, -1):
                if lines[at].lstrip().startswith(cursor) and not self._is_item(lines[at]):
                    menu = self._menu_at(lines, at, cursor)
                    if menu is not None and len(menu.options) >= 2:
                        return menu
        return None

    def _is_item(self, line: str) -> bool:
        """An item of the conversation starts here: an echoed message, never a cursor on a choice."""
        return self.layout is not None and self.layout.is_item(line) and not self._is_choice(line)

    def _titled(self, rule: RuleConfig, dialog: list[str] | None, place: Place | None) -> Place | None:
        """The dialog `rule` looks in: one drawn with no frame opens with its title, there once, before any talk."""
        title = self.titles.get(rule.name)
        if title is None or dialog is None or self.layout is None or place is None or place.whole:
            return place
        if self.layout.has_item(dialog, self._is_choice):  # first: it is told near the end of a long screen
            return place
        at = [i for i, line in enumerate(dialog) if title.match(line)]
        if len(at) != 1:
            return place
        return self._whole(dialog[at[0] :], [])

    def _about(self, place: Place, details: list[ScreenPattern] | None) -> tuple[str | None, str | None]:
        """The tool a dialog is about and what it would do, from its own lines and the item right above it."""
        if not place.whole:
            return None, None
        tool = self.context_tool.match(place.item[0]) if self.context_tool and place.item else None
        said = tool.group(1).strip() or None if tool is not None and tool is not TIMED_OUT else None
        return said, self._detail_of("\n".join(place.shown), details)

    def _interaction(self, screen: str, dialog: list[str] | None, missing: bool) -> Classification | None:
        """A live interaction area where a dialog can be (`[interaction]`), tried after every rule that asks
        something: a footer of key hints at the bottom, or the lowest cursor on a list of choices that ends at the
        bottom. The agent waits on the owner then, whether or not its choices can all be read (`options` may be
        empty: the app says so and offers the terminal)."""
        if not self.interaction.declared or not dialog:
            return None
        shown = left_of_preview(dialog)
        menu = self._live_menu(shown)
        # Choices come only from the live block: with a footer alone, a list above it may be an older one, and
        # approving would press keys for it. Then none are read and the owner answers in the terminal.
        if menu is None and self.interaction.footer_line(shown) is None:
            return None
        return Classification(
            AgentState.NEEDS_ANSWER,
            INTERACTION_RULE,
            menu,
            detail=self._title(dialog),
            kind=DIALOG,
            box_missing=missing,
        )

    def _live_menu(self, lines: list[str]) -> Menu | None:
        """The list under the lowest cursor, when its cursor line is a choice (numbered, or with a checkbox), it
        has another choice in its column, and it ends at the bottom (`Interaction.ends_at_bottom`): a list quoted
        in a reply or in tool output, with more output under it, is none."""
        for cursor in (self.config.menu.cursor, *self.config.menu.other_cursors):
            at = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].lstrip().startswith(cursor)), None)
            if at is None:
                continue
            text = lines[at].lstrip()[len(cursor) :].strip()
            if not (_NUMBERED.match(text) or self._checkbox(text) is not None):
                return None
            menu = self._menu_at(lines, at, cursor)
            if menu is None or len(menu.options) < 2 or menu.start is None:
                return None
            end = menu.end
            if menu.goes_on and end + 1 < len(lines) and self._hidden(lines[end + 1]) is not None:
                end += 1
            return menu if self.interaction.ends_at_bottom(lines, end) else None
        return None

    def _choice_row(self, lines: list[str]) -> Row:
        """Whether what is drawn like the input box is a dialog's row, by the list it is part of, whatever is under it:
        its text is the choice after the last one of the numbered list right above it, and going up from there the line
        the dialog opens with comes before any item of the conversation. An item first: a reply's list, and the owner's
        draft."""
        cursor = self.config.menu.cursor
        if self.layout is None or self.layout.closing is None or self.layout.above is None or self.layout.framed:
            return Row.BOX
        if not self.footer_guard or not any(self._row_number(line, cursor) for line in lines):
            return Row.BOX  # before the slower look for the box
        lines = self._plain_box(lines)
        at = self.layout.block(lines)
        number = None if at is None else self._row_number(lines[at], cursor)
        if at is None or number is None or self.layout.is_scrolled(lines):
            return Row.BOX
        column = len(lines[at]) - len(lines[at][len(cursor) :].lstrip())
        last = self._list_above(lines, at - 1, column)
        if last is None or int(number) != last[1] + 1:
            return Row.BOX
        for up in range(last[0], -1, -1):
            if self._starts_item(lines, up):
                return Row.BOX
            if self._is_rule(lines[up]):
                return Row.DIALOG
        return Row.UNSURE

    @staticmethod
    def _row_number(line: str, cursor: str) -> str | None:
        """The number of the choice the cursor is on, at the pane's left edge."""
        found = _NUMBERED.match(line[len(cursor) :].strip()) if line.startswith(cursor) else None
        return found.group(1) if found is not None else None

    @staticmethod
    def _list_above(lines: list[str], end: int, column: int) -> tuple[int, int] | None:
        """The last choice of the numbered list that ends right above line `end`, its numbers in `column`: its line and
        its number. Blank lines, and lines indented deeper (a wrapped label, a description), are part of it."""
        for at in range(end - 1, -1, -1):
            line = lines[at]
            if not line.strip():
                continue
            if line[:column].strip():
                return None
            if line[column : column + 1].isspace():
                continue
            found = _NUMBERED.match(line[column:].rstrip())
            return None if found is None else (at, int(found.group(1)))
        return None

    def _row_unsure(self, lines: list[str]) -> bool:
        """A dialog's row by its number alone, where the screen shows neither the line the dialog opens with nor an item
        of the conversation: it can be a draft under a long reply. The dialog's own footer under it tells."""
        if self._choice_row(lines) is not Row.UNSURE or self.layout is None:
            return False
        lines = self._plain_box(lines)
        span = self.layout.box(lines, any_text=True)
        return not isinstance(span, tuple) or not self._footer_under_box(lines[span[1] + 1 :])

    def _guards_footer(self, lines: list[str]) -> bool:
        """Whether a footer of keys under what looks like the input box makes it a dialog's. Never under a box whose
        draft scrolls: no dialog has its rules, and what is under it are hints ("ctrl+g to edit in Vim")."""
        return self.footer_guard and not (self.layout is not None and self.layout.is_scrolled(lines))

    def _footer_under_box(self, after: list[str]) -> bool:
        """A footer among the lines after an input box's match: a dialog's cursor row, not the box. Logged once per
        runtime with the footer's keys alone (no screen text), so a status-bar hint not yet in `not_footer` or
        `chrome` shows in the log, not as a prompt that never ends."""
        footer = self.interaction.held_footer(after, self._is_rule)
        if footer is None:
            return False
        if not self._footer_guard_logged:
            self._footer_guard_logged = True
            keys = ", ".join(self.interaction.keys_of(footer))
            logger.info("runtime %s: footer under the box, read as a dialog: %s", self.name, keys)
        return True

    def _title(self, dialog: list[str]) -> str | None:
        """A dialog's first line under its top rule (`panel_rule`), as the dialog rules say it."""
        if self.panel_rule is None:
            return None
        for i, line in enumerate(dialog[:-1]):
            found = self.panel_rule.match(line)
            if found is not None and found is not TIMED_OUT:
                title = next((rest.strip() for rest in dialog[i + 1 :] if rest.strip()), None)
                return title[:200] if title else None
        return None

    def _resets_at(self, rule: RuleConfig, text: str, now: datetime | None) -> datetime | None:
        """When the limit the rule's screen shows lifts (`resets`), from the text it matched."""
        pattern = self.resets.get(rule.name)
        found = pattern.search(text) if pattern is not None else None
        if found is None or found is TIMED_OUT:
            return None
        said = found.groupdict().get("at") or (found.group(1) if found.re.groups else found.group())
        if now is None:  # this machine's local time, its daylight saving time included
            return reset_time(said or "", rule.resets_formats, datetime.now().astimezone())
        return reset_time(said or "", rule.resets_formats, now, now.tzinfo)

    def suggestion_line_of(self, screen: str) -> str | None:
        """The text in the input box's line, when it could be a suggestion (to be checked in colour, by
        `suggestion_of`): only while the box shows at the bottom."""
        if self.suggestion_line is None:
            return None
        lines = self.chat_of(screen)[0].rstrip().splitlines()
        span = self._box_span(lines)
        if not isinstance(span, tuple):
            return None
        for line in lines[span[0] : span[1] + 1]:
            if found := self.suggestion_line.match(line):
                return found.group(1).strip() or None
        return None

    def suggestion_of(self, ansi: str) -> str | None:
        """The suggestion on a screen with its colours: the input line's text, drawn in its style."""
        if self.suggestion_line is None or self.suggestion_style is None:
            return None
        raw = self.chat_of(ansi)[0].rstrip().splitlines()
        plain_lines = [ANSI.sub("", line) for line in raw]
        span = self._box_span(plain_lines)
        if not isinstance(span, tuple):
            return None
        for i in range(span[0], span[1] + 1):
            found = self.suggestion_line.match(plain_lines[i])
            if not found or not (style := self.suggestion_style.search(raw[i])):
                continue
            text = found.group(1).strip()
            if "faint" in style.groupdict():
                if self.reads_box:
                    matched = self._typed_match(plain_lines)
                    if matched is None or matched[1] != i or matched[0].strip() != text:
                        return None
                if not self._hint(style, text):
                    return None
            return text or None
        return None

    def queue_of(self, screen: str) -> Queue:
        """Whether a message waits in the agent's queue, and whether it can be sent in now (`SendQueuedConfig`)."""
        said = self.config.send_queued
        if said is None or self.layout is None or self.queued_shown is None or self.queued_box_empty is None:
            return Queue.NONE
        lines = self.chat_of(screen)[0].rstrip().splitlines()
        box = self.box_at(lines)
        if not isinstance(box, int):
            return Queue.NONE
        message = self.layout.said_above(lines, box)
        if message is None:
            return Queue.NONE
        above = [line for line in lines[message:box] if line.strip()]
        if not self.queued_shown.search("\n".join(above)):
            return Queue.NONE
        return Queue.READY if self.queued_box_empty.match("\n".join(lines[box:])) else Queue.DRAFT

    def background_tasks_of(self, screen: str) -> list[str]:
        """What its status bar says still runs in the background (`BackgroundTasksConfig`), as "1 shell"; none when a
        pattern ran out of time, as half a list would be a wrong one."""
        return (self._told_under_box(screen, self.background_task_patterns) or [])[:MOST_BACKGROUND_TASKS]

    def helpers_may_run(self, screen: str) -> bool:
        """Whether an agent its agent started may still run, which can ask for a permission at any moment: by its status
        bar, one whose kind is cut or not known included. Also where the bar cannot be read. Shells, monitors and timers
        are none. False for a runtime that names no such bar."""
        for patterns, marks in ((self.background_task_patterns, []), (self.helper_patterns, self.bar_mark)):
            told = self._told_under_box(screen, patterns, marks)
            if told is None or may_ask(told):
                return True
        return False

    def _told_under_box(self, screen: str, patterns: Sequence[Any], marks: Sequence[Any] = ()) -> list[str] | None:
        """Each thing `patterns` find in the lines under its box, once; with `marks` only in those that one of them
        finds. None: the box is not seen, or one ran out of time."""
        if not patterns:
            return []
        lines = self.chat_of(screen)[0].rstrip().splitlines()
        span = self._box_span(lines)
        if not isinstance(span, tuple):
            return None
        told: list[str] = []
        for line in lines[span[1] + 1 :]:
            marked = [mark.search(line) for mark in marks]
            if TIMED_OUT in marked:
                return None
            if marks and not any(marked):
                continue
            for pattern in patterns:
                rest = line
                while rest and (found := pattern.search(rest)) is not None:
                    if found is TIMED_OUT:
                        return None
                    text = " ".join((found.group(1) if found.re.groups else found.group()).split())
                    if text and text not in told:
                        told.append(text)
                    rest = rest[max(found.end(), 1) :]
        return told

    def _hint(self, style: re.Match[str], typed: str) -> bool:
        """A rule with a named 'faint' group checks the attributes of its span. Another
        branch may match a literal hint. Neither can hide more lines or a pasted image."""
        if "\n" in typed.rstrip():
            return False
        if self.submit_image and self.submit_image.search(typed) is not None:
            return False
        span = style.group("faint")
        return span is None or is_faint(span)

    def _submit_match(self, lines: list[str]) -> tuple[Found, int]:
        """The input box by `SubmitConfig.box`, and the line it was matched from: from the first line `prompt` finds
        one on, else on the whole screen. TIMED_OUT too when there are two: which one shows is not known."""
        if self.submit_box is None:
            return None, 0
        lines = self._plain_box(lines)
        prompt = self.prompt.search("\n".join(lines)) if self.prompt is not None else None
        if prompt is TIMED_OUT:
            return TIMED_OUT, 0
        offset = prompt.string.count("\n", 0, prompt.start()) if prompt is not None else 0
        found = self.submit_box.search("\n".join(lines[offset:]))
        if found is None or found is TIMED_OUT:
            return found, offset
        # What starts further down than its text does is another one; not the same one from a line of its own frame.
        typed = self._typed_of(found, offset)
        other = self.submit_box.search("\n".join(lines[typed[1] + 1 :])) if typed is not None else None
        if other is not None:
            if other is not TIMED_OUT and not self._two_boxes_logged:
                self._two_boxes_logged = True
                logger.warning(
                    "%s: [submit] box finds two input boxes on a screen, so nothing is typed or approved there: say "
                    "where its box is with a [layout] that has `typed`", self.name,
                )  # fmt: skip
            return TIMED_OUT, offset
        if not self._guards_footer(lines):
            return found, offset
        if self._choice_row(lines) is not Row.BOX or self._footer_under_box(self._under(found)):
            return None, offset
        return found, offset

    @staticmethod
    def _under(box: re.Match[str]) -> list[str]:
        """What follows the box's closing rule: a dialog's footer there makes it a cursor row of the dialog."""
        return box.string[box.end(1) :].split("\n")[2:] if box.re.groups else []

    def _typed_match(self, lines: list[str]) -> tuple[str, int] | None:
        """What is typed in the input box (`_box_match`, group 1) and the index of its first line in `lines`;
        None when the box does not show, or that is not known."""
        return self._typed_of(*self._box_match(lines))

    def _box_match(self, lines: list[str]) -> tuple[Found, int]:
        """The input box, group 1 what is typed in it, and the line it was matched from: where the layout says the box
        is, else by `[submit] box`."""
        if self.layout is None or self.layout.typed is None:
            return self._submit_match(lines)
        if self.layout.is_scrolled(lines):
            return None, 0  # only a part of what is typed shows
        at, lines = self.layout.block(lines), self.layout.plain(lines)
        box = None if at is None else self.layout.inside(lines, at)
        found = None if box is None else self.layout.typed.match(box)
        if at is None or found is None or found is TIMED_OUT or self.layout.framed:
            return found, at or 0
        if self.layout.closing is not None and self.footer_guard and self._footer_under_box(self._under(found)):
            return None, at
        if self._choice_row(lines) is not Row.BOX:
            return None, at
        return found, at

    @property
    def reads_box(self) -> bool:
        """Whether it says how to read its input box (`box_state`): its layout does, or its `[submit]`."""
        return self.submit_box is not None or (self.layout is not None and self.layout.typed is not None)

    @property
    def asks_cursor(self) -> bool:
        """Whether where the cursor is says that its box has the keys (`Layout.has_keys`)."""
        return self.layout is not None and self.layout.framed

    @property
    def takes_first_images(self) -> bool:
        """Whether a first message with pictures can wait for its input box: its layout tells when that box is empty,
        and its messages are typed there (not given to a server of its own, `[server]`)."""
        return self.layout is not None and self.layout.typed is not None and self.config.server is None

    @property
    def tells_empty(self) -> bool:
        """Whether its input box can be told empty for certain (`composer_empty`)."""
        return self.layout is not None and self.reads_box

    @property
    def resumes_in_pane(self) -> bool:
        """Whether muxtower's line may be typed there after a usage limit (`sessions/limit_resume.py`)."""
        return self.tells_empty and self.config.resume_after_limit

    def composer_empty(self, ansi: str, cursor: tuple[int, int] | None = None) -> bool:
        """Its input box shows for certain and holds nothing. False where no layout tells (`[layout]`)."""
        if self.layout is None or not self.reads_box:
            return False
        lines = [ANSI.sub("", line) for line in self.chat_of(ansi)[0].rstrip().splitlines()]
        if self.layout.read(lines).composer is None or self.typed_text(ansi, cursor) != "" or self.input_disabled(ansi):
            return False
        if not self.layout.has_keys(lines, cursor):
            return False
        if self.layout.closing is None:
            # Nothing marks where the box ends. Its hint shows on its first line: empty. That line blank: only with
            # nothing at all under it, as a draft can open with blank lines, wherever the cursor is.
            typed = self._typed_of(*self._box_match(lines))
            if typed is None or typed[0].strip():
                return typed is not None
            return cursor is not None and cursor[1] == typed[1] and not any(ln.strip() for ln in lines[typed[1] + 1 :])
        return True

    def shell_mode(self, ansi: str) -> bool:
        """Its input box shows in shell mode: what is typed there, or already is, runs as a command."""
        lines = [ANSI.sub("", line) for line in self.chat_of(ansi)[0].rstrip().splitlines()]
        return self.layout is not None and self.layout.shell_at(lines) is not None

    def input_disabled(self, ansi: str) -> bool:
        """Its input box shows, and takes no message now (`SubmitConfig.disabled`), read on a capture with colours. Says
        nothing of what is in it: a draft can be drawn faint with the whole box (`typed_text`)."""
        raw = self.chat_of(ansi)[0].rstrip().splitlines()
        lines = [ANSI.sub("", line) for line in raw]
        box = self._typed_of(*self._box_match(lines)) if self.submit_disabled else None
        return box is not None and self._takes_none(raw[box[1]], lines[box[1]]) is True

    def _takes_none(self, raw: str, line: str) -> bool | Unfinished:
        """`input_disabled` of the box's first line, as captured and plain. TIMED_OUT: a pattern did not finish, and
        no other one says so."""
        said: bool | Unfinished = False
        for pattern in self.submit_disabled:
            found = pattern.match(line)
            if found is TIMED_OUT:
                said = TIMED_OUT
            if found is None or found is TIMED_OUT:
                continue
            spans = [found.span(n) for n in range(1, len(found.groups()) + 1) if found.group(n)]
            if spans and all(faint_at(raw, *span) for span in spans):
                return True
        return said

    def box_state(self, captured: tuple[str, tuple[int, int] | None] | None, *, message: bool = True) -> BoxState:
        """What its input box holds, by one capture with colours and tmux's cursor (None: the capture failed), for a
        runtime that says how to read it (`reads_box`). `message`: what is to be typed is a message, which a box can
        refuse to take (`input_disabled`); a slash command it still takes."""
        if captured is None:
            return BoxState.NOT_KNOWN
        ansi, cursor = captured
        raw = self.chat_of(ansi)[0].rstrip().splitlines()
        lines = [ANSI.sub("", line) for line in raw]
        if self._asked_below(lines) is not None:
            return BoxState.TAKEN  # by a draft, or by a dialog that would take the keys: no one's words pass either
        if self.layout is not None and self.layout.is_scrolled(lines):
            return BoxState.SHELL if self.layout.shell_at(lines) is not None else BoxState.TAKEN
        box = self._typed_of(*self._box_match(lines))
        if box is None:
            if self._ends_a_draft(lines):
                return BoxState.TAKEN
            if self._quoting_draft(lines):
                shell = self.layout is not None and self.layout.shell_at(lines) is not None
                return BoxState.SHELL if shell else BoxState.TAKEN
            return BoxState.NOT_KNOWN
        if message and self.submit_disabled:
            takes_none = self._takes_none(raw[box[1]], lines[box[1]])
            if takes_none is not False:
                return BoxState.DISABLED if takes_none is True else BoxState.NOT_KNOWN
        typed = self.typed_text(ansi, cursor)
        if typed is None:
            return BoxState.NOT_KNOWN
        if self.layout is not None and self.layout.shell_at(lines) is not None:
            return BoxState.SHELL
        if typed:
            return BoxState.TAKEN
        if self.layout is not None and self.layout.read(lines).composer is None:
            return BoxState.NOT_KNOWN  # empty, with a dialog under it that its layout names: the keys are the dialog's
        if self.layout is not None and not self.layout.has_keys(lines, cursor):
            return BoxState.NOT_KNOWN  # empty, with a menu over it: asked last, as a draft or shell mode stays one
        return BoxState.EMPTY

    def _typed_of(self, found: Found, offset: int) -> tuple[str, int] | None:
        """`_typed_match` from the box's match, made from line `offset` on."""
        if found is None or found is TIMED_OUT:
            return None
        pos = found.start(1) if found.start(1) >= 0 else found.start()
        at = offset + found.string.count("\n", 0, pos)
        return found.group(1) or "", at

    def typed_in(self, screen: str) -> str | None:
        """What is typed in the input box at the bottom (`_box_match`, group 1); None when the box does not
        show, or that is not known."""
        matched = self._typed_match(self.chat_of(screen)[0].rstrip().splitlines())
        return None if matched is None else matched[0]

    def typed_text(self, ansi: str, cursor: tuple[int, int] | None = None) -> str | None:
        """What is typed in the input box, read on a capture with colours: "" when it holds nothing, or only a
        placeholder or a suggestion (`SubmitConfig.placeholder`, or a `ghost` with tmux's `cursor` (x, y) on the
        capture); None when no box shows."""
        raw = self.chat_of(ansi)[0].rstrip().splitlines()
        plain = [ANSI.sub("", line) for line in raw]
        while plain and not plain[-1].strip():
            plain.pop()
        if self._asked_below(plain) is not None:
            return None  # an Enter for what is typed there could answer a dialog
        found, offset = self._box_match(plain)
        matched = self._typed_of(found, offset)
        if matched is None:
            return None
        typed, at = matched
        if self.layout is not None and self.layout.shell_at(plain) is not None:
            return typed  # its mark is no placeholder, nor what may be suggested after it
        if not typed.strip():
            return self._typed_below(plain, at, cursor)
        if self.layout is not None and self.layout.is_hint(typed):
            return ""
        if self.submit_placeholder and (style := self.submit_placeholder.search(raw[at])):
            if "faint" not in style.groupdict() or self._hint(style, typed):
                return ""
        submitted = self.config.submit.ghost if self.config.submit else None
        own = self.layout.ghost if self.layout is not None else None
        if (submitted or own) and found is not None and found is not TIMED_OUT:
            if self.submit_image and self.submit_image.search(typed) is not None:
                return typed  # a picture pasted in is never a ghost
            span = self._box_text_span(offset, found)
            if submitted is not None and ghost_only(submitted, raw, *span, cursor):
                return ""
            # The layout's own only where it sees its box: over a dialog it names (`not_composer`), "not known" would
            # let more through (the owner's command) than the text it still counts as.
            if self.layout is not None and own is not None and ghost_only(own, raw, *span, cursor, carried=True):
                return "" if self.layout.read(plain).composer is not None else typed
        return typed

    def _typed_below(self, lines: list[str], at: int, cursor: tuple[int, int] | None) -> str:
        """Of a box whose first line, `at`, is blank: with no edge under it, a draft that opens with blank lines reads
        like an empty box over its footer. It is a draft when the cursor is on a later line (what is there down to it),
        or when more than one block is under it: the last is the footer. Else it counts as empty."""
        if self.layout is None or self.layout.closing is not None:
            return ""
        if cursor is not None and cursor[1] > at:
            text = "\n".join(lines[at + 1 : cursor[1] + 1])
            return text if text.strip() else "\n"
        return "\n".join(line.strip() for line in lines[at + 1 :]).strip().rpartition("\n\n")[0]

    def _box_text_span(self, offset: int, found: re.Match[str]) -> tuple[int, int, int]:
        """Where group 1 of the box's match from line `offset` on lies: its first line, its first character there,
        its last line."""
        begin = found.start(1) if found.start(1) >= 0 else found.start()
        end = found.end(1) if found.end(1) >= 0 else begin
        first = offset + found.string.count("\n", 0, begin)
        start = begin - (found.string.rfind("\n", 0, begin) + 1)
        last = offset + found.string.count("\n", 0, max(begin, end - 1)) if end > begin else first
        return first, start, last

    def context_of(
        self, dialog: list[str], details: list[ScreenPattern] | None = None
    ) -> tuple[str | None, str | None]:
        """The tool a dialog is about and what it would do, from the dialog's own lines (`ContextConfig`), its
        detail by `details` when its rule has its own."""
        top = None
        if self.context_top:
            top = next((i for i in range(len(dialog) - 1, -1, -1) if self.context_top.match(dialog[i])), None)
        tool = self._tool_above(dialog, top) if top is not None else None
        return tool, self._detail_of("\n".join(dialog[top or 0 :]), details)

    def _tool_above(self, lines: list[str], top: int) -> str | None:
        """The tool of the call right above line `top`, which a dialog opens with (`ContextConfig.tool`)."""
        if self.context_tool is None:
            return None
        if self.layout is not None:
            above = self.layout.item_above(lines, top)[:1]
        elif self.context_stop is not None:
            above = lines[:top]
        else:
            return None  # an older call could not be told from the one it is about
        for line in reversed(above):
            found = self.context_tool.match(line)
            if found is TIMED_OUT:
                return None
            if found is not None:
                return found.group(1).strip() or None
            if any(p is not None and p.match(line) is not None for p in (self.context_top, self.context_stop)):
                return None
        return None

    def _detail_of(self, text: str, details: list[ScreenPattern] | None) -> str | None:
        most = self.config.context.detail_chars
        for pattern in self.context_detail if details is None else details:
            found = pattern.search(text)
            detail = "\n".join(_text_of(found.group(1) or "")) if found else ""
            if detail:
                return detail if len(detail) <= most else detail[: most - 1].rstrip() + "…"
        return None

    def _captured_menu(
        self,
        dialog: list[str],
        asked: int,
        rows: list[str],
        label: ScreenPattern | None = None,
        width: int | None = None,
    ) -> Menu | None:
        """A complete list from the matched dialog, whose question is line `asked`: each choice a number and its words,
        however they wrap, or a line that is a `label` and the description under it, down to the next, wrapped as the
        pane's `width` makes it. A redraw can leave two highlights, duplicate numbers or a missing row. Never navigate a
        partial list."""
        cursor = self.config.menu.cursor
        if sum(line.lstrip().startswith(cursor) for line in dialog[asked:]) != 1:
            return None
        if any(line.lstrip().startswith(cursor) and not self._is_message(dialog, i)
               for i, line in enumerate(dialog[:asked])):  # fmt: skip
            return None
        if label is not None:
            read = [label.match(row.rstrip()) for row in rows]
            opens = [n for n, found in enumerate(read) if found is not None]
            said = [rows[n].strip().removeprefix(cursor).strip() for n in opens]
            ends = [*opens[1:], len(rows)]
            alone = [end == at + 1 for at, end in zip(opens, ends, strict=False)]
            bare = any(alone) and not all(alone)  # a description under each, or under none
            # One there twice: a description's wrapped rest can read as a label, and an arrow would stop short of it.
            if TIMED_OUT in read or opens[:1] != [0] or bare or len(set(said)) != len(said):
                return None
            under = [n for n in range(1, len(rows) - 1) if n not in opens and n + 1 not in opens]
            if under and (width is None or any(_cells(row.rstrip()) > width for row in rows)):
                return None  # not known, or not drawn at this width: what wrapped is not known either
            if not all(_wrapped_at(width or 0, rows[n], rows[n + 1]) for n in under):
                return None
        labels = self._unwrapped(rows) if label is None else [rows[n] for n in opens]
        highlighted = [i for i, row in enumerate(labels) if row.lstrip().startswith(cursor)]
        if len(highlighted) != 1 or len(labels) < 2:
            return None
        menu = self._menu_at(labels, highlighted[0], cursor)
        if menu is None or len(menu.options) != len(labels):
            return None
        if any(o.key != str(i) or not o.label for i, o in enumerate(menu.options, 1)):
            return None
        if label is None:
            return menu
        if all(alone):
            return menu
        told = [self._joined(rows[a + 1 : b]).lstrip() for a, b in zip(opens, ends, strict=True)]
        options = [Option(key=o.key, label=f"{o.label} · {more}") for o, more in zip(menu.options, told, strict=True)]
        return Menu(options=options, cursor=menu.cursor, goes_on=menu.goes_on)

    def _is_message(self, lines: list[str], at: int) -> bool:
        """The cursor's glyph there opens one of the owner's messages in the conversation: a blank line above it, and
        no list's choice. Else it can be a draft that quotes all that is under it: its box's edge is above it, or
        nothing is, the screen starting there."""
        return at > 0 and not lines[at - 1].strip() and not self._is_choice(lines[at])

    def _unwrapped(self, rows: list[str]) -> list[str]:
        """A numbered list's choices, a line each: what does not start with a number goes on the one above."""
        cursor, choices = self.config.menu.cursor, list[str]()
        for row in rows:
            if not choices or _NUMBERED.match(row.lstrip().removeprefix(cursor).strip()):
                choices.append(row.rstrip())
            else:
                choices[-1] = self._joined([choices[-1], row])
        return choices

    @staticmethod
    def _joined(rows: list[str]) -> str:
        """Lines a pane wrapped, as one: what is drawn wide wraps between any two characters, with no space there."""
        text = rows[0].rstrip()
        for row in rows[1:]:
            said = row.strip()
            text += ("" if _wide(text[-1:], said[:1]) else " ") + said
        return text

    def parse_menu(self, screen: str, notes: bool = False, known: bool = False) -> Menu | None:
        """The lowest block of 2+ choices around a cursor line, below the conversation's last item; with none on the
        screen, only one that surely begins there (`_is_asked`). A lone cursor line is the prompt input. With
        `notes` (a rule's `menu_notes`: a list of settings), a line without a value is a note, not a choice."""
        if self.config.menu.rule_only:
            return None
        shown = self.chat_of(screen)[0].rstrip().splitlines()
        box = self.box_at(shown)
        if self._panel_unsure(box) or self._row_unsure(shown) or (isinstance(box, int) and not known):
            return None  # above the box only a rule that knows the dialog by name tells it from one quoted there
        where = self.dialog_lines(shown, box, with_frame=True) or []
        item = next((at for at in range(len(where) - 1, -1, -1) if self._starts_item(where, at)), None)
        lines = left_of_preview(where if item is None else where[item + 1 :])
        for cursor in (self.config.menu.cursor, *self.config.menu.other_cursors):
            for at in range(len(lines) - 1, -1, -1):
                if not lines[at].lstrip().startswith(cursor):
                    continue
                menu = self._menu_at(lines, at, cursor, notes)
                if menu is not None and len(menu.options) >= 2:
                    if menu.start is None or not self._is_asked(lines, menu, item is not None, known):
                        return None
                    return menu
                if self.layout is None:
                    break  # what is above the lowest cursor may be long said, and nothing tells
        return None

    def question_menu(self, screen: str) -> Menu | None:
        """The list of a question the agent told of itself (its hook), to answer it: read whatever its footer says, as
        what it offers is known. None while the input box shows, which a question takes the place of."""
        if self.box_at(self.chat_of(screen)[0].rstrip().splitlines()) is not None:
            return None
        return self.parse_menu(screen, known=True)

    def _is_asked(self, lines: list[str], menu: Menu, below_item: bool, known: bool) -> bool:
        """Whether a list is a dialog's own, with its first choice on the screen: under the line the dialog opens with;
        or as the last thing there, below the item it follows or a line of its question. A reply that quotes a list
        goes on under it; and with the first choices off the screen each would be taken for another. `known`: a rule
        told the dialog by its words, so what is under its list may be a footer the runtime does not describe, and a
        list numbered from 1 is whole without its question."""
        if any(self._is_rule(line) for line in lines[: menu.first]):
            return True
        if not below_item:
            said = any(line.strip() and self._hidden(line) is None for line in lines[: menu.opens])
            said = said or (known and self._is_numbered(lines[menu.first]))
            if not said or menu.options[0].key != str(menu.start):  # a number of its own, or how many are hidden above
                return False
        if known or self.layout is None or self.layout.ends_in_dialog(lines):
            return True
        return self._unknown_under(lines, menu) is None

    def _is_numbered(self, line: str) -> bool:
        """A choice with a number of its own, the cursor on it or not."""
        text = line.strip()
        for cursor in (self.config.menu.cursor, *self.config.menu.other_cursors):
            text = text.removeprefix(cursor).strip()
        return _NUMBERED.match(text) is not None

    def _panel_unsure(self, box: int | None | Unfinished) -> bool:
        """Whether a dialog above the input box can be one the conversation quotes: a runtime without a `[layout]` does
        not say what an item looks like. Its state is told and it can be denied, but no choice is offered."""
        return self.layout is None and isinstance(box, int)

    def _menu_at(self, lines: list[str], at: int, cursor: str, notes: bool = False) -> Menu | None:
        cursor_line = lines[at]
        if not cursor_line.lstrip()[len(cursor) :].strip():
            return None
        column = len(cursor_line) - len(cursor_line.lstrip()) + len(cursor)
        column += len(cursor_line[column:]) - len(cursor_line[column:].lstrip())  # text start
        if cursor_line[column:].startswith(CHOSEN):  # "❯ ✔ Dark mode": the others line up with "Dark"
            rest = cursor_line[column + len(CHOSEN) :]
            column += len(CHOSEN) + len(rest) - len(rest.lstrip())

        numbered_menu = bool(_NUMBERED.match(cursor_line.lstrip()[len(cursor) :].strip()))
        # The cursor on a list's action row ("  ❯ Submit" under "  [✔] docs") sits in the checkboxes' column:
        # the list's column is the cursor's, and that row one of its choices.
        action_at = None
        indent = len(cursor_line) - len(cursor_line.lstrip())
        above = lines[at - 1] if at > 0 else ""
        if (
            self._checkbox(cursor_line[column:]) is None
            and not above[:indent].strip()
            and self._checkbox(above[indent:]) is not None
        ):
            action_at, column = at, indent

        def kind(line: str) -> str | None:
            """ "choice" (text starts exactly at `column`), "more" (a wrapped label or a choice's description,
            indented deeper), "gap" (a blank line between numbered choices, as Codex spaces them)."""
            head, body = line[:column], line[column:]
            if not line.strip():
                return "gap" if numbered_menu else None
            if numbered_menu and _RULE_LINE.match(line):
                return "rule"  # a rule between numbered choices ("Chat about this" under its own)
            if not body.strip() or head.replace(cursor, "").replace(CHOSEN, "").strip():
                return None
            if self._not_a_choice(body.strip()) or self._hidden(body) is not None:
                # A scroll hint, a search field: the list ends there.
                return None
            if body[:1].isspace():
                return "more"
            # Among numbered choices a line without a number is not one: Codex asks "Implement this plan?"
            # on the line right above its choices, in the same column.
            return "choice" if not numbered_menu or _NUMBERED.match(body.strip()) else None

        first = at
        while first > 0 and kind(lines[first - 1]) is not None:
            first -= 1
        opens = first
        while kind(lines[first]) in ("more", "gap", "rule"):  # a block cannot start with a continuation
            first += 1
        last = at
        while last + 1 < len(lines) and kind(lines[last + 1]) is not None:
            last += 1
        while kind(lines[last]) in ("gap", "rule"):
            last -= 1
        spaced = any(kind(lines[i]) == "gap" for i in range(first, last + 1))
        block = range(first, last + 1)
        dropped = _notes(lines, block, at, column, lambda i: kind(lines[i]) == "choice") if notes else set()

        # TUIs wrap at spaces and split a word only when it is longer than a whole line (long paths). So a
        # continuation joins without a space only after a full-width line that is one unbroken token. The
        # width comes from lines outside the menu: real screens have a full-width separator above it. In a
        # menu spaced by blank lines the deeper lines are each choice's description.
        outside = [line.rstrip() for j, line in enumerate(lines) if not first <= j <= last]
        width = max((len(line) for line in outside), default=0)
        # A menu wraps its text short of the screen's edge (its indent, its frame): a line wrapped there is about as
        # wide as the widest line of the block, and most of the screen.
        cells = max((_cells(lines[j].rstrip()) for j in range(first, last + 1)), default=0)
        screen_cells = max((_cells(line) for line in outside), default=0)
        labels: list[str] = []
        cursor_index = 0
        label_at: int | None = None  # where the label of the last choice starts, after its checkbox
        # A list's action row comes after all its checkbox rows: a shallower line above one is a wrapped label.
        boxed = [i for i in range(first, last + 1) if i != action_at and self._boxed(lines[i][column:]) is not None]
        last_box = max(boxed, default=last + 1)
        for i in range(first, last + 1):
            if kind(lines[i]) in ("gap", "rule") or i in dropped:
                continue
            text = lines[i][column:].strip()
            if i == action_at:
                text = text[len(cursor) :].strip()
            deeper = len(lines[i]) - len(lines[i].lstrip())
            if (
                kind(lines[i]) == "more"
                and label_at is not None
                and i > last_box
                and deeper < label_at
                and self._checkbox(text) is None
            ):
                labels.append(text)  # the list's action row, not a wrapped label
                label_at = None
                continue
            if kind(lines[i]) == "more" and labels:
                previous = lines[i - 1]
                one_token = " " not in previous.strip()
                # Wide (CJK) text wraps between any two characters, with no space to put back.
                cut = (one_token and abs(len(previous.rstrip()) - width) <= 1) or (
                    _wide(labels[-1][-1:], text[:1])
                    and _cells(previous.rstrip()) >= max(cells - 2, screen_cells * 3 // 5)
                )
                labels[-1] += " · " + text if spaced and labels[-1].count(" · ") == 0 else ("" if cut else " ") + text
                continue
            if i == at:
                cursor_index = len(labels)
            box = self._boxed(lines[i][column:]) if i != action_at else None
            label_at = None if box is None else column + box
            labels.append(text)
        goes_on, start = self._goes_on(lines, first, last, numbered_menu)
        options = []
        for position, label in enumerate(labels, start or 1):
            numbered = _NUMBERED.match(label)
            key, text = (numbered.group(1), numbered.group(2)) if numbered else (str(position), label)
            options.append(Option(key=key, label=text.strip()))
        return Menu(options, cursor_index, end=last, first=first, opens=opens, goes_on=goes_on, start=start)

    def _hidden(self, line: str) -> tuple[str, int] | None:
        """Where a line says that choices are out of sight (`MenuConfig.hidden_choices`: the group's name), and how
        many; None when it says no such thing."""
        text = line.strip()
        for pattern in self.hidden_choices:
            found = pattern.match(text)
            if found is not None and found is not TIMED_OUT:
                for where, count in found.groupdict().items():
                    if count is not None and count.isdecimal():
                        return where, int(count)
                return "some", 0
        return None

    def _goes_on(self, lines: list[str], first: int, last: int, numbered: bool) -> tuple[bool, int | None]:
        """`Menu.goes_on` and `Menu.start` of the list on lines `first` to `last`, by the lines right next to it."""
        above = self._hidden(lines[first - 1]) if first > 0 else None
        below = self._hidden(lines[last + 1]) if last + 1 < len(lines) else None
        if above is not None and above[0] == "lines":  # of the text above it
            above = None
        if above is None and below is None:
            return False, 1
        if numbered:
            return True, 1
        if above is not None and above[0] == "above":
            return True, above[1] + 1
        return True, 1 if above is None and below is not None and below[0] == "below" else None

    def _boxed(self, text: str) -> int | None:
        """Where the label of a choice with a checkbox starts in `text` (after its number, "4. [ ] …"); None
        without a checkbox. A deeper line under such a list that starts before that is the list's own row."""
        numbered = _NUMBER_HEAD.match(text)
        head = numbered.end() if numbered else 0
        box = self._checkbox(text[head:])
        return None if box is None else head + box

    def _checkbox(self, text: str) -> int | None:
        """The length of the checkbox `text` starts with (`MenuConfig.checkboxes`); None without one."""
        for pattern in self.checkboxes:
            found = pattern.match(text)
            if found is not None and found is not TIMED_OUT and found.end() > 0:
                return found.end()
        return None

    def is_free_text(self, label: str) -> bool:
        """Whether `label` (without its checkbox) is, whole, the empty row for the owner's own answer."""
        for pattern in self.free_text:
            found = pattern.match(label)
            if found is not None and found is not TIMED_OUT and found.end() == len(label):
                return True
        return False

    def _not_a_choice(self, text: str) -> bool:
        for pattern in self.not_choices:
            found = pattern.search(text)
            if found is not None and found is not TIMED_OUT:
                return True
        return False

    def holds_input(self, rule: str | None, *, typed: bool = True) -> bool:
        """Whether text sent while the dialog `rule` matched shows waits for it to close. Not `typed` (it goes to the
        agent's own server, never into the dialog): only where the rule itself says so."""
        return (typed and self.config.hold_dialog_input) or any(
            r.hold_input for r in self.config.rules if r.name == rule
        )

    def cannot_name(self, rule: str | None) -> bool:
        """Whether `rule` tells only that a dialog is up, not which (`RuleConfig.unnamed`, or its key hints alone)."""
        return rule == INTERACTION_RULE or any(r.unnamed for r in self.config.rules if r.name == rule)

    def has_own_deny(self, rule: str | None) -> bool:
        return any(r.deny for r in self.config.rules if r.name == rule)

    def skips(self, rule: str | None) -> bool:
        """Whether `rule` names a question that the deny keys leave whole (`RuleConfig.skippable`)."""
        return any(r.skippable for r in self.config.rules if r.name == rule) and bool(self.deny_keys(rule))

    def deny_keys(self, rule: str | None) -> list[Step]:
        """The keys that say no to the dialog `rule` matched: its own (`deny`), else the runtime's."""
        own = next((r.deny for r in self.config.rules if r.name == rule), None)
        return own if own is not None else self.config.deny.send

    @property
    def panel_close(self) -> list[Step]:
        """The keys that close the agent's own panel (`[panel] close`, else its deny keys)."""
        return self.config.panel.close if self.config.panel.close is not None else self.config.deny.send

    def trusts_repository(self, rule: str, text: str) -> bool:
        """Whether answering this trust dialog (`rule`, on `text`) trusts the folder's whole repository: what its
        `scope_repository` says, and when that cannot be told (no pattern, the search ran out of time), it does."""
        scope = self.repository_scopes.get(rule)
        if scope is None:
            return True
        found = scope.search(text)
        return found is TIMED_OUT or found is not None

    def choose_option(self, state: AgentState, options: list[Option], plan: PlanPick = "auto") -> str | None:
        """A state listed under [approve.prefer] uses only its own patterns (an empty list means a
        person always decides); other states fall back to [approve].default, but a trust prompt never: unless
        a runtime lists choices for it, trusting is never recommended or picked (the owner's own decision).
        A plan whose choices the runtime tells apart (`[approve.plan]`): the kind `plan` asks for, else the manual
        one, else none."""
        if state not in self.prefer and state == AgentState.NEEDS_TRUST:
            return None
        if state in self.prefer:
            patterns = self.prefer[state]
        elif state == AgentState.PLAN_REVIEW and self.plan_choices is not None:
            patterns = [*(self.plan_choices["auto"] if plan == "auto" else []), *self.plan_choices["manual"]]
        else:
            patterns = self.default
        for pattern in patterns:
            for option in options:
                if pattern.search(option.label):
                    return option.key
        return None

    def select_steps(self, menu: Menu, key: str) -> list[Step]:
        """Arrow keys from the highlighted option to `key`, then confirm. Never types digits, so a
        stray keystroke cannot land in the next dialog or the prompt."""
        target = next(i for i, o in enumerate(menu.options) if o.key == key)
        move = self.config.approve.down_key if target > menu.cursor else self.config.approve.up_key
        return [Step(key=move)] * abs(target - menu.cursor) + [Step(key=self.config.approve.confirm_key)]


def _wrapped_at(width: int, text: str, rest: str) -> bool:
    """Whether a pane `width` cells wide is why `rest` is not on `text`: its first word had no room there. What is drawn
    wide wraps between any two characters."""
    text, said = text.rstrip(), rest.strip()
    first = next((n for n, char in enumerate(said) if char.isspace() or _wide(char, char)), len(said))
    space = 0 if _wide(text[-1:]) or _wide(said[:1]) else 1  # beside one there may have been none
    return _cells(text) + space + _cells(said[: max(first, 1)]) > width


def inherited_fields() -> list[str]:
    """The RuntimeConfig fields an override leaving them out takes from the shipped file (`Shipped`)."""
    return [name for name, info in RuntimeConfig.model_fields.items() if SHIPPED in info.metadata]


def _with_a_box(shipped: RuntimeConfig, data: dict[str, Any], file: str) -> None:
    """An owner's file that replaces a shipped runtime and says nowhere what is typed in its input box takes the shipped
    `[layout]`: without it, a dialog quoted in a draft reads as one."""
    layout, submit = data.get("layout"), data.get("submit")
    if isinstance(layout, dict) and layout.get("typed") or isinstance(submit, dict) and submit.get("box"):
        return
    if shipped.layout is None or shipped.layout.typed is None:
        return
    logger.warning(
        "runtime file %s says nowhere what is typed in its input box, so the shipped [layout] is used%s: give its own "
        "[layout] a `typed`", file, " in place of its own" if layout else "",
    )  # fmt: skip
    data["layout"] = shipped.layout


def _warn_replaced(shipped: RuntimeConfig, data: dict[str, object], file: str) -> None:
    """One warning, as the owner's `file` replaces a shipped runtime: it no longer gets the shipped file's
    updates, and what it leaves out that is not inherited (`Shipped`) is gone: those fields, and the shipped
    rules it does not name."""
    inherited = set(inherited_fields())
    left_out = [
        name
        for name, info in RuntimeConfig.model_fields.items()
        if name not in inherited and name not in data
        and getattr(shipped, name) != info.get_default(call_default_factory=True)
    ]  # fmt: skip
    if "rules" in data and isinstance(rules := data["rules"], list):
        named = {rule.name for rule in rules if isinstance(rule, RuleConfig)}
        missing = [rule.name for rule in shipped.rules if rule.name not in named]
    else:
        missing = []
    parts = [f"{file} replaces the shipped runtime {shipped.name}: it no longer gets the shipped file's updates"]
    if left_out:
        parts.append(f"left out, so off or default: {', '.join(left_out)}")
    if missing:
        parts.append(f"shipped rules it lacks: {', '.join(missing)}")
    logger.warning("; ".join(parts))


def _whole(pattern: str) -> str:
    return rf"(?:{pattern})\Z"


def checked_rule(rule: object) -> RuleConfig:
    """A rule of a runtime file as the runtime keeps it, its patterns compiled; ValueError when it cannot be."""
    parsed = RuleConfig.model_validate(rule)
    ScreenPattern(parsed.name, parsed.pattern, DOTALL)
    if parsed.sender:
        ScreenPattern(parsed.name, parsed.sender, MULTILINE)
    for pattern in parsed.detail or []:
        ScreenPattern(parsed.name, pattern)
    if parsed.choice_label is not None:
        ScreenPattern(parsed.name, _whole(parsed.choice_label))
    if parsed.resets:
        ScreenPattern(parsed.name, parsed.resets, MULTILINE)
    return parsed


GHOST_TABLES = ("layout", "submit")  # what can hold a `ghost`


def without_bad_ghost(data: dict[str, Any], name: str, file: str, shipped: object = None) -> None:
    """A ghost of the table `name` (`[submit.ghost]`, `[layout.ghost]`) that fails its checks goes alone, logged: the
    box is still checked, with the `shipped` ghost (an overlay's), else ghost text counting as typed (as with none)."""
    table = data.get(name)
    ghost = table.get("ghost") if isinstance(table, dict) else None
    if not isinstance(table, dict) or ghost is None:
        return
    try:
        GhostConfig.model_validate(ghost)
    except ValueError:
        logger.error("ignoring [%s.ghost] in runtime file %s: it does not pass its checks", name, file)
        if shipped is None:
            del table["ghost"]
        else:
            table["ghost"] = copy.deepcopy(shipped)


def check_submit(table: object) -> None:
    """ValueError unless `[submit]` can be used, its patterns compiled."""
    said = SubmitConfig.model_validate(table)
    if said.box:
        ScreenPattern("submit.box", said.box, MULTILINE)
    for field_name, extra in (("image", said.image), ("placeholder", said.placeholder)):
        if extra:
            ScreenPattern(f"submit.{field_name}", extra)


def without_needs_trust(data: dict[str, Any], file: str) -> None:
    """S1: a trust dialog is never auto-approved, whatever a runtime file says (overlay or replace)."""
    states = data.get("auto_approve_states")
    if isinstance(states, list) and AgentState.NEEDS_TRUST in states:
        logger.error(
            "ignoring needs_trust in auto_approve_states in runtime file %s: a trust dialog is never auto-approved",
            file,
        )
        data["auto_approve_states"] = [s for s in states if s != AgentState.NEEDS_TRUST]


# Settings that once said in how many lines to look: everything is read where it is now (`[layout]`).
DROPPED_COUNTS = (
    ("panel_lines",),
    ("prompt_last_lines",),
    ("menu", "search_last_lines"),
    ("context", "last_lines"),
    ("context", "tool_lines"),
    ("submit", "last_lines"),
    ("send_queued", "last_lines"),
)


def without_counts(data: dict[str, Any]) -> list[str]:
    """An owner's file from when screens were read by a number of lines, without those settings, which are named. A
    rule's `last_lines` is read as `since_last_item`, its `choice_lines` as `choices_unknown`."""
    found = []
    for *tables, key in DROPPED_COUNTS:
        table: object = data
        for name in tables:
            table = table.get(name) if isinstance(table, dict) else None
        if isinstance(table, dict) and key in table:
            del table[key]
            found.append(".".join([*tables, key]))
    rules = data.get("rules")
    for rule in rules if isinstance(rules, list) else []:
        if isinstance(rule, dict) and "last_lines" in rule:
            if rule.pop("last_lines") != 0:
                rule.setdefault("since_last_item", True)
            found.append(f"rules.{rule.get('name')}.last_lines")
        if isinstance(rule, dict) and "choice_lines" in rule:
            if rule.pop("choice_lines") != 1:
                rule.setdefault("choices_unknown", True)
            found.append(f"rules.{rule.get('name')}.choice_lines")
    return found


def _rules_since(data: dict[str, Any]) -> list[str]:
    rules = data.get("rules")
    named = [r for r in rules if isinstance(r, dict)] if isinstance(rules, list) else []
    return [str(r.get("name")) for r in named if r.get("since_last_item") is True]


def _tell_counts(runtime: "Runtime", file: str, ignored: list[str], since: list[str]) -> None:
    """The one warning of an owner's file about what is read by its place: the settings `ignored` (`without_counts`),
    and what a runtime without a `[layout]` cannot do. `since`: the file's rules read from the last item on."""
    said = []
    if ignored:
        said.append(
            f"ignoring {', '.join(ignored)}: dialogs, the input box and what is queued are read whole, wherever they "
            "are, and a rule of work, idle or an error that had last_lines from the start of the conversation's last "
            "item"
        )
    said += [
        f"Rule {rule.name} tells its dialog and offers no choices: say in `choice_label` what a line that opens one "
        "looks like"
        for rule in runtime.config.rules
        if rule.choices_unknown and f"rules.{rule.name}.choice_lines" in ignored
    ]
    if runtime.layout is None:
        kept = {rule.name for rule in runtime.config.rules}
        needs = [
            f"rule {name} is left out, as nothing says where the conversation's last item starts"
            for name in since
            if name not in kept
        ]
        if runtime.draft_unknown:
            needs.append(
                "a dialog below what can be its input box is told, but offers no choices and stops every message, as a "
                "draft that quotes one looks the same"
            )
        if runtime.panel_rule is not None:
            needs.append(
                "no choices are offered for a dialog above its input box, as one the conversation quotes looks the same"
            )
        if needs:
            said.append(
                f"With no [layout], {'; '.join(needs)}: add a [layout] with the `item` a line of the conversation "
                "starts with"
            )
    if said:
        logger.warning("runtime file %s: %s", file, ". ".join(said))


def checked_since(config: RuntimeConfig) -> RuntimeConfig:
    """`config` without the rules that need a `[layout]` it does not have (`since_last_item`); `_tell_counts` tells."""
    if config.layout is not None or not any(rule.since_last_item for rule in config.rules):
        return config
    return config.model_copy(update={"rules": [rule for rule in config.rules if not rule.since_last_item]})


def replaced_runtime(
    data: dict[str, Any],
    directory: Path | resources.abc.Traversable,
    file: str,
    source: str,
    default: "Runtime | None",
    *,
    today: bool = False,
) -> "Runtime":
    """A runtime file read whole: a new runtime, a shipped one, or an owner's file that replaces a shipped runtime
    (`replace = true`: only `Shipped` fields come from `default` when it leaves them out). `today`: as releases
    before overlays read it (the migration guard's other side): no S1, no warning. ValueError when the file cannot
    be used at all."""
    rules = data.get("rules")
    if isinstance(rules, list):
        kept = []
        for i, rule in enumerate(rules, 1):
            try:
                kept.append(checked_rule(rule))
            except ValueError:
                logger.error("ignoring invalid rule %d in runtime file %s", i, file)
        data["rules"] = kept
    for table in GHOST_TABLES:
        without_bad_ghost(data, table, file)
    if isinstance(submit := data.get("submit"), dict):
        try:
            check_submit(submit)
        except ValueError:
            logger.error("ignoring [submit] in runtime file %s: typed messages are not checked", file)
            data["submit"] = None  # off, not the shipped one: the owner's file meant something else
    if isinstance(stop := data.get("stop"), dict):
        try:
            StopConfig.model_validate(stop)
        except ValueError:
            logger.error("ignoring [stop] in runtime file %s: no escalation when its pane closes", file)
            data["stop"] = None  # off, not the shipped one: the owner's file meant something else
    if "usage" in data:  # a bad entry goes alone, logged; a bad table turns usage off for this runtime
        data["usage"] = checked_usage(data["usage"], file)
    if "server" in data:
        try:
            ServerConfig.model_validate(data["server"])
        except ValueError:
            logger.error("ignoring [server] in runtime file %s: its panes run unlinked", file)
            data["server"] = None  # unlinked, not the shipped one: the owner's file meant something else
    if "label" in data and not (isinstance(data["label"], str) and len(data["label"]) <= LABEL_CHARS):
        logger.error("ignoring label in runtime file %s: up to %d characters of text", file, LABEL_CHARS)
        data["label"] = None  # its name, not the shipped label: the owner's file meant something else
    if not today:
        without_needs_trust(data, file)
    # Its own mark, read beside it (a bad one is no mark, not the shipped one); else the shipped file's.
    icon = read_icon(directory, data["icon"], file) if "icon" in data else None
    if "icon" in data and icon is None:
        data["icon"] = None
    elif "icon" not in data and default is not None:
        icon = default.icon
    if default is not None:
        _with_a_box(default.config, data, file)
        if not today:
            _warn_replaced(default.config, data, file)
        if "concierge" in data:
            from muxtower.runtimes.overlay_checks import pinned_concierge  # noqa: PLC0415 - overlay imports this module

            data["concierge"] = pinned_concierge(data["concierge"], data.get("hooks"), default.config, file)
        for name in inherited_fields():
            data.setdefault(name, getattr(default.config, name))
    config = checked_box(RuntimeConfig.model_validate(data), file)
    config = _checked_launch(checked_since(config), file)
    if (
        default is None
        and source == "user"
        and config.concierge
        and not within_own_host_tools(config.concierge.allowed_tools)
    ):
        logger.error(
            "ignoring [concierge] in runtime file %s: a runtime of your own may let it use only %s",
            file, ", ".join(sorted(OWN_HOST_TOOLS)),
        )  # fmt: skip
        config = config.model_copy(update={"concierge": None})
    runtime = Runtime(config, f"{source}:{file}", icon)
    if default is not None:
        runtime.shipped = default.config
    return runtime


def _read_dir(directory: Path | resources.abc.Traversable) -> list[tuple[str, dict[str, Any]]]:
    """Each TOML file of `directory`, in file-name order, parsed; one that does not parse is left out, logged."""
    files: list[tuple[str, dict[str, Any]]] = []
    if not directory.is_dir():
        return files
    for entry in sorted(directory.iterdir(), key=lambda e: e.name):
        if not entry.name.endswith(".toml"):
            continue
        try:
            files.append((entry.name, tomllib.loads(entry.read_text())))
        except ValueError as exc:
            logger.error("ignoring runtime file %s: %s", entry.name, exc)
    return files


def _one_per_name(files: list[tuple[str, dict[str, Any]]]) -> list[tuple[str, dict[str, Any]]]:
    """The last file in name order for each runtime name, as before; each other one refused, logged (D9)."""
    last = {data["name"]: file for file, data in files if isinstance(data.get("name"), str)}
    kept = []
    for file, data in files:
        named = data.get("name")
        if isinstance(named, str) and last[named] != file:
            logger.error("ignoring runtime file %s: %s also names %s", file, last[named], named)
            continue
        kept.append((file, data))
    return kept


def _load_dir(
    directory: Path | resources.abc.Traversable,
    source: str,
    shipped: dict[str, Runtime] | None = None,
    shipped_data: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Runtime]:
    """The runtimes of `directory`. With `shipped` (the owner's folder), a file naming a shipped runtime overlays it
    (`runtimes/overlay.py`), unless it says `replace = true`."""
    from muxtower.runtimes.overlay import overlay_runtime  # noqa: PLC0415 - overlay imports this module

    found: dict[str, Runtime] = {}
    files = _read_dir(directory)
    for file, data in _one_per_name(files) if shipped is not None else files:
        try:
            ignored = without_counts(data) if shipped is not None else []
            since = _rules_since(data)
            named = data.get("name")
            default = shipped.get(named) if shipped and isinstance(named, str) else None
            if shipped is not None and default is None and "replace" in data:
                logger.error("ignoring replace in runtime file %s: it names no shipped runtime", file)
            if default is None:
                data.pop("replace", None)
                runtime = replaced_runtime(data, directory, file, source, None)
            elif data.get("replace") is True:
                data.pop("replace")
                runtime = replaced_runtime(data, directory, file, source, default)
            else:
                assert isinstance(named, str) and shipped_data is not None
                runtime = overlay_runtime(default, shipped_data[named], data, directory, file)
            found[runtime.name] = runtime
            if shipped is not None:
                _tell_counts(runtime, file, ignored, since)
        except ValueError as exc:
            # A broken user file must not take the daemon down; log and keep the shipped default.
            logger.error("ignoring runtime file %s: %s", file, exc)
    return found


def merge_path(path: str) -> list[str]:
    """The keys of an `mcp_env_merge` path ("mcp", "a.b")."""
    return [part for part in path.split(".") if part]


def checked_box(config: RuntimeConfig, file: str) -> RuntimeConfig:
    """`config` with one way to read its input box (`[layout] typed`, else `[submit] box`), and with no queue it cannot
    read; what goes is logged."""
    submit, typed = config.submit, config.layout is not None and config.layout.typed is not None
    changed: dict[str, Any] = {}
    if submit is not None and submit.box is not None and typed:
        logger.warning(
            "ignoring submit.box in runtime file %s: its input box, and what is typed in it, is read by [layout]", file
        )
        changed["submit"] = submit.model_copy(update={"box": None})
    elif submit is not None and submit.box is None and not typed:
        logger.error(
            "ignoring [submit] in runtime file %s: typed messages are not checked, as nothing says how to read its "
            "input box: add `typed` to its [layout], or `box` to its [submit]", file,
        )  # fmt: skip
        changed["submit"] = None
    if config.send_queued is not None and config.layout is None:
        logger.warning(
            "ignoring [send_queued] in runtime file %s: what a message opens with is said by a [layout], and it has "
            "none", file,
        )  # fmt: skip
        changed["send_queued"] = None
    return config.model_copy(update=changed) if changed else config


def _checked_launch(config: RuntimeConfig, file: str) -> RuntimeConfig:
    """`config` without the launch entries it cannot use, each logged; the rest of the runtime stays. An
    `mcp_env` value named in `mcp_env_merge` must be a JSON object with an object on its merge path once
    `{mcp_url}` is filled in (else it could not be merged, and the owner's would be blamed): that variable goes.
    `prompt_args` must take the prompt: else none are given, and the prompt goes after `--`."""
    mcp_env, merge, prompt_args = dict(config.mcp_env), dict(config.mcp_env_merge), config.prompt_args
    for key, path in config.mcp_env_merge.items():
        try:
            value: object = json.loads(mcp_env.get(key, "").replace("{mcp_url}", "http://127.0.0.1/v1/mcp"))
        except ValueError:
            value = None
        for part in merge_path(path):
            value = value.get(part) if isinstance(value, dict) else None
        if not isinstance(value, dict):
            logger.error(
                "ignoring mcp_env %s in runtime file %s: not a JSON object with an object at %r", key, file, path
            )
            mcp_env.pop(key, None)
            merge.pop(key)
    if prompt_args and not any("{prompt}" in arg for arg in prompt_args):
        logger.error("ignoring prompt_args in runtime file %s: none of them holds {prompt}", file)
        prompt_args = []
    if not prompt_args:  # a first prompt still goes, after `--`, which its CLI may not read: said where it is given
        logger.warning(
            "runtime file %s says no prompt_args: a first prompt is passed as `-- <prompt>`, which %s may not read",
            file, config.binary,
        )  # fmt: skip
    model_args, effort_args = config.model_args, config.effort_args
    if model_args and not any("{model}" in arg for arg in model_args):
        logger.error("ignoring model_args in runtime file %s: none of them holds {model}", file)
        model_args = []
    if effort_args and not any("{effort}" in arg for arg in effort_args):
        logger.error("ignoring effort_args in runtime file %s: none of them holds {effort}", file)
        effort_args = []
    trigger_mode = config.trigger_start_mode
    if trigger_mode is not None and trigger_mode not in (m.id for m in config.permission_modes):
        logger.error("ignoring trigger_start_mode in runtime file %s: not one of its permission_modes", file)
        trigger_mode = None
    summarizer = config.summarizer
    if summarizer is not None and summarizer not in SUMMARIZERS:
        logger.error("ignoring summarizer in runtime file %s: no such adapter (%s)", file, ", ".join(SUMMARIZERS))
        summarizer = None
    plugin = config.processes
    if plugin is not None and plugin not in PROCESS_PLUGINS:
        logger.error("ignoring processes in runtime file %s: no such plugin (%s)", file, ", ".join(PROCESS_PLUGINS))
        plugin = None
    transcript = config.transcript
    if transcript is not None and transcript not in TRANSCRIPT_FORMATS:
        logger.error("ignoring transcript in runtime file %s: no such format (%s)", file, ", ".join(TRANSCRIPT_FORMATS))
        transcript = None
    if plugin is not None and transcript is None:  # its panes are linked, but their transcripts read by a guess
        logger.warning("runtime file %s names processes but no transcript: its transcripts are told by name", file)
    server = config.server
    if server is not None and server.protocol not in LINKED_PROTOCOLS:
        logger.error("ignoring [server] in runtime file %s: no such protocol (%s)", file, ", ".join(LINKED_PROTOCOLS))
        server = None
    elif server is not None and not pins_loopback(LINKED_PROTOCOLS[server.protocol], server.args):
        flag = LINKED_PROTOCOLS[server.protocol].host_flag
        logger.error("ignoring [server] in runtime file %s: its args must give %s 127.0.0.1", file, flag)
        server = None
    elif server is not None and config.hooks:
        # A hook and a link would both write the one state a session keeps of its agent (`LiveSession.hook`).
        logger.error("ignoring [server] in runtime file %s: a runtime with hooks cannot also link", file)
        server = None
    continues = config.continues_remote_control
    if continues and not config.resume:  # the conversation's id would be typed in as a first prompt
        logger.error("ignoring continues_remote_control in runtime file %s: it has no resume arguments", file)
        continues = False
    from muxtower.hooks.harnesses import harness  # noqa: PLC0415 - the harnesses import this module

    harnessed = harness(config.hooks)
    concierge = checked_concierge(config.concierge, file, harnessed.guards if harnessed else frozenset())
    checked = (mcp_env, merge, prompt_args, trigger_mode, summarizer, plugin, transcript, continues, server, concierge)
    if (*checked, model_args, effort_args) == (
        config.mcp_env, config.mcp_env_merge, config.prompt_args, config.trigger_start_mode, config.summarizer,
        config.processes, config.transcript, config.continues_remote_control, config.server, config.concierge,
        config.model_args, config.effort_args,
    ):  # fmt: skip
        return config
    return config.model_copy(
        update={
            "mcp_env": mcp_env,
            "mcp_env_merge": merge,
            "prompt_args": prompt_args,
            "model_args": model_args,
            "effort_args": effort_args,
            "trigger_start_mode": trigger_mode,
            "summarizer": summarizer,
            "processes": plugin,
            "transcript": transcript,
            "continues_remote_control": continues,
            "server": server,
            "concierge": concierge,
        }
    )


def load_runtimes(
    user_dir: Path | None, marks_dir: Path | None = None, *, managed: dict[str, str] | None = None
) -> dict[str, Runtime]:
    """The shipped runtimes, then the owner's files in `user_dir` over them; then each mark in `marks_dir`
    (`<runtime>.svg`, `read_marks`) over the mark its runtime file gave."""
    defaults = resources.files("muxtower.runtimes") / "defaults"
    runtimes = _load_dir(defaults, "builtin")
    if user_dir is not None:
        shipped_data = {data["name"]: data for _, data in _read_dir(defaults) if isinstance(data.get("name"), str)}
        runtimes.update(_load_dir(user_dir, "user", runtimes, shipped_data))
    if marks_dir is not None:
        for name, icon in read_marks(marks_dir, set(runtimes)).items():
            # Downloads are display overrides. Keep the base shape in sessions and node hellos.
            if not managed or managed.get(name) != hashlib.sha256(icon.svg).hexdigest():
                runtimes[name].icon = icon
    return runtimes


@lru_cache
def builtin_spec(name: str) -> RuntimeConfig:
    entry = resources.files("muxtower.runtimes") / "defaults" / f"{name}.toml"
    return RuntimeConfig.model_validate(tomllib.loads(entry.read_text()))
