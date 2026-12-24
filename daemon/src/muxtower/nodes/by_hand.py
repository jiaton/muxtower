"""How the owner updates a muxtower that does not update itself: the one place the command comes from, for a node's
own status and log, `muxtower`, and the hub about a node (`NodeInfo.update_how`).

A node tells its hub facts of its install only (`InstallFacts`, in its hello), never a command: the hub makes the
command from them, so nothing a node says is pasted into a terminal as it came."""

import shlex
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from muxtower.updates.eligible import Where
from muxtower.updates.install import BREW_COMMAND
from muxtower.updates.models import InstallKind


class InstallFacts(BaseModel):
    """How the muxtower that says it was installed."""

    kind: InstallKind
    where: Where | None = Field(default=None, description="why it is not muxtower's own to change; null: it is")
    python: str = Field(max_length=4096, description="its interpreter")
    user: bool = Field(default=False, description="a `pip install --user`")
    source: bool = Field(default=False, description="run from a checkout, not a release")

    @field_validator("python")
    @classmethod
    def _one_plain_line(cls, value: str) -> str:
        if not value.isprintable():  # it goes in a command the owner pastes
            raise ValueError("not a path that can be shown as it is")
        return value


class UpdateByHand(BaseModel):
    command: str | None = Field(description="what to run on that machine; null: none is known to fit, see `note`")
    note: str = Field(
        description="what to do after the command, or, without one, instead; a command in it is between backticks"
    )

    def said(self) -> str:
        return f"run `{self.command}` here, {self.note}" if self.command else self.note


def by_hand(install: InstallFacts | None, version: str, place: Literal["here", "there"] = "here") -> UpdateByHand:
    """What to do to run `version`. `install` None: a node too old to say how it was installed."""
    pinned = f"muxtower=={version}"
    pipx, uv_tool = f"pipx install --force {pinned}", f"uv tool install --force {pinned}"
    restart = "then restart muxtower"
    if install is None:
        note = f"use the tool that installed it {place} (`{pipx}`, `{uv_tool}` or `{BREW_COMMAND}`), {restart}"
        return UpdateByHand(command=None, note=note)
    if install.source:
        note = f"muxtower runs from a source checkout {place}: update the checkout, {restart}"
        return UpdateByHand(command=None, note=note)
    if install.where == Where.CONTAINER:
        note = (
            f"muxtower runs in a container {place}: rebuild its image with muxtower {version} (`pip install {pinned}` "
            "in the image), then restart the container from it"
        )
        return UpdateByHand(command=None, note=note)
    python = shlex.quote(install.python)
    commands = {
        InstallKind.BREW: BREW_COMMAND,
        InstallKind.PIPX: pipx,
        InstallKind.UV_TOOL: uv_tool,
        InstallKind.UV_PIP: f"uv pip install --python {python} {pinned}",
        InstallKind.PIP: f"{python} -m pip install {'--user ' if install.user else ''}{pinned}",
    }
    command = commands.get(install.kind)
    if command is None:
        note = f"install muxtower {version} with the tool that installed it {place}, {restart}"
        return UpdateByHand(command=None, note=note)
    return UpdateByHand(command=command, note=restart)
