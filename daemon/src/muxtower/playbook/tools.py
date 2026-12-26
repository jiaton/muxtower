"""Edit one exact part through local MCP, with the same versions as the app."""

from collections.abc import Callable

from pydantic import BaseModel, ConfigDict, Field, field_validator

from muxtower.errors import Invalid
from muxtower.mcp.local import local_caller
from muxtower.mcp.tool import Tool
from muxtower.playbook.service import PROJECTS, SHARED, Mode, PlaybookStore, PutPlaybook
from muxtower.teams.service import PROJECT_CHARS

GET = "get_playbook_part"
WRITE = "write_playbook"
SCOPE = 'Use "shared" (affects every team inheriting it) or "projects/<exact project name>".'
MODE = "Use add for shared. For a project, add follows shared and replace hides shared even if the text is empty."


class PartArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    scope: str = Field(description=SCOPE)

    @field_validator("scope")
    @classmethod
    def exact_scope(cls, scope: str) -> str:
        if scope == SHARED:
            return scope
        project = scope.removeprefix(PROJECTS)
        if (
            not scope.startswith(PROJECTS)
            or len(project) > PROJECT_CHARS
            or not project.isprintable()
            or " ".join(project.split()) != project
            or any(piece in ("", ".", "..") for piece in project.split("/"))
        ):
            raise ValueError(SCOPE)
        return scope


class WriteArgs(PutPlaybook, PartArgs):
    mode: Mode = Field(description=MODE)
    base_version: int = Field(ge=0, description="Part version from get_playbook_part, 0 only for first creation.")


class PlaybookTools:
    def __init__(self, store: PlaybookStore, project: Callable[[str], str | None], changed: Callable[[], None]) -> None:
        self.store = store
        self.project = project
        self.changed = changed

    def tools(self) -> list[Tool]:
        return [
            Tool(GET, "Read one editable part as JSON, including its integer version.", PartArgs, self.get),
            Tool(
                WRITE,
                "Replace the entire text of one part on the local hub. Read it with get_playbook_part first. "
                "A session can edit its current registered project or explicitly edit shared.",
                WriteArgs,
                self.write,
            ),
        ]

    def _author(self, scope: str) -> str:
        caller = local_caller()
        if not caller.session_id:
            return caller.actor  # the local CLI
        if caller.current_launch is None or not caller.current_launch():
            raise Invalid("use the current MCP credential of an uninterrupted local agent session")
        if scope != SHARED:
            project = self.project(caller.session_id)
            if not project or scope != PROJECTS + project:
                raise Invalid("use your current registered project exactly; check my_team and reload the part")
        return caller.actor

    def get(self, args: PartArgs) -> str:
        with self.store.db.transaction():
            self._author(args.scope)
            return self.store.part(args.scope).model_dump_json()

    def write(self, args: WriteArgs) -> str:
        if args.scope == SHARED and args.mode != "add":
            raise Invalid(MODE)
        # Project moves and renames use this same database. No team cache lock under the database lock.
        with self.store.db.transaction():
            author = self._author(args.scope)
            saved = self.store.put(args.scope, args, author)
        self.changed()
        return saved.model_dump_json()
