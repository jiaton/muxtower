"""Read and edit exactly one versioned playbook part on the local hub."""

import argparse
import sys
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from muxtower.cli.client import DaemonError, LocalDaemon
from muxtower.playbook.service import MAX_TEXT, SHARED, PlaybookPart
from muxtower.playbook.tools import GET, MODE, SCOPE, WRITE, PartArgs, WriteArgs


def _text(path: str) -> str:
    limit = 4 * MAX_TEXT + 1
    try:
        if path == "-":
            raw = sys.stdin.buffer.read(limit)
        else:
            with Path(path).open("rb") as source:
                raw = source.read(limit)
        if len(raw) == limit:
            raise DaemonError(f"playbook text exceeds {MAX_TEXT} characters")
        return raw.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise DaemonError("cannot read playbook text as UTF-8") from exc


def cmd_playbook(args: argparse.Namespace, daemon: LocalDaemon) -> int:
    try:
        part = PartArgs(scope=args.scope)
        if args.action == "put":
            if part.scope == SHARED:
                print("Editing shared affects every team that inherits it.", file=sys.stderr)
            edit = WriteArgs(
                scope=part.scope, base_version=args.base_version, text=_text(args.file), mode=args.mode, note=args.note
            )
            result = daemon.local_tool(WRITE, edit)
        else:
            result = daemon.local_tool(GET, part)
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        raise DaemonError(f"{error['loc'][0]}: {error['msg']}") from None
    try:
        saved = PlaybookPart.model_validate_json(result)
    except ValidationError:
        raise DaemonError("invalid playbook response; read the part again before retrying") from None
    if saved.scope != part.scope:
        raise DaemonError("unexpected playbook scope; verify the part before retrying")
    print(saved.model_dump_json())
    return 0


def add_playbook_parser(sub: Any) -> None:
    parser = sub.add_parser("playbook", help="get or put one playbook part on the local hub", description=SCOPE)
    actions = parser.add_subparsers(dest="action", required=True)
    get = actions.add_parser("get", help="read the text, mode and integer version as JSON")
    put = actions.add_parser("put", help="save a complete replacement text", description=MODE)
    for command in (get, put):
        command.add_argument("scope", help=SCOPE)
        command.set_defaults(func=cmd_playbook)
    put.add_argument("--base-version", required=True, type=int, help="version from get (0 for first creation)")
    put.add_argument("--mode", required=True, choices=("add", "replace"), help=MODE)
    put.add_argument("--file", required=True, help="UTF-8 file or - for stdin; empty clears the part")
    put.add_argument("--note", help="optional history note")
