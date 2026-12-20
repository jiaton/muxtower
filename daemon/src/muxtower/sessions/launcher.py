"""Starting a session: in a tmux session of muxtower's own, or without a terminal in a source that runs
its runtime so (`HeadlessStarter`: Codex in muxtower's own app-server)."""

import os
import shutil
from typing import Protocol

from muxtower.errors import Conflict, ConflictCode, Invalid
from muxtower.runtimes.model_discovery import read_cli_defaults
from muxtower.runtimes.models import EffortInfo, ModeInfo, ModelInfo, RuntimeInfo
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.launch import normalize_effort, normalize_model
from muxtower.sessions.models import CreateSession, Session
from muxtower.sessions.ports import HeadlessStarter
from muxtower.terminal.images import decoded
from muxtower.terminal.models import SendInput


class NodeStarter(Protocol):
    def create(
        self,
        name: str,
        request: CreateSession,
        *,
        continuation_source: str | None = None,
        remember_prefs: bool = False,
    ) -> Session: ...


def _first(request: CreateSession) -> SendInput:
    return SendInput(text=request.prompt or "", enter=True, images=request.images)


class Launcher:
    def __init__(
        self, directory: SessionDirectory, starters: list[HeadlessStarter], nodes: NodeStarter | None = None
    ) -> None:
        self.directory = directory
        self.starters = {s.runtime: s for s in starters}
        self.nodes = nodes  # a node of this daemon starts it, when asked to (`CreateSession.node`)

    def headless_runtimes(self) -> set[str]:
        return set(self.starters)

    def runtimes(self) -> list[RuntimeInfo]:
        local = self.directory.local
        prefs = local.launch_prefs.all() if local.launch_prefs is not None else {}
        catalog = local.model_catalog
        out: list[RuntimeInfo] = []
        for rt in local.runtimes.values():
            pref = prefs.get(rt.name)
            if catalog is not None:
                models, discovered = catalog.lookup(rt.config)
            else:
                models, discovered = [ModelInfo(id=m.id, label=m.label) for m in rt.config.models], False
            efforts = [EffortInfo(id=e.id, label=e.label) for e in rt.config.effort_levels]
            effort_ids = {e.id for e in efforts}
            cli_model, cli_effort = read_cli_defaults(rt.config, home=catalog.home if catalog is not None else None)
            default_model = (
                (pref.model if pref and pref.model else None)
                or cli_model
                or (models[0].id if discovered and models else None)
                or rt.config.default_model
                or (models[0].id if models else None)
            )
            default_effort = next(
                (
                    candidate
                    for candidate in (
                        pref.effort if pref and pref.effort else None,
                        cli_effort,
                        rt.config.default_effort,
                        efforts[0].id if efforts else None,
                    )
                    if candidate and candidate in effort_ids
                ),
                None,
            )
            out.append(
                RuntimeInfo(
                    name=rt.name,
                    label=rt.config.display_label,
                    icon=rt.icon.id if rt.icon else None,
                    binary=rt.config.binary,
                    available=shutil.which(rt.config.binary) is not None,
                    has_hooks=rt.config.hooks is not None,
                    headless=rt.name in self.starters,
                    first_images=rt.takes_first_images,
                    first_images_headless=rt.name in self.starters and self.starters[rt.name].takes_images,
                    permission_modes=[
                        ModeInfo(id=m.id, label=m.label, dangerous=m.dangerous) for m in rt.config.permission_modes
                    ],
                    default_mode=local.launch_defaults(rt.name)[0],
                    supports_model=bool(rt.config.model_args) or rt.name in self.starters,
                    models=models,
                    default_model=default_model,
                    effort_levels=efforts,
                    default_effort=default_effort,
                )
            )
        return out

    def create(
        self,
        request: CreateSession,
        *,
        continuation_source: str | None = None,
        remember_prefs: bool = False,
    ) -> Session:
        if request.account_id is not None and request.headless:
            raise Conflict("account selection is unavailable", code=ConflictCode.ACCOUNT_UNAVAILABLE)
        if request.node is not None:
            if self.nodes is None:
                raise Conflict("no node has joined this daemon")
            return self.directory.get(
                self.nodes.create(
                    request.node,
                    request,
                    continuation_source=continuation_source,
                    remember_prefs=remember_prefs,
                ).id
            )
        if request.images:
            self._check_images(request)
        if not request.headless and request.images:
            # Pictures are pasted in, which an agent just started may not take yet: the whole message is held before
            # this answers, and goes in once it does (`first_message.py`).
            bare = request.model_copy(update={"prompt": None, "images": []})
            session = self.directory.local.create(
                bare, continuation_source=continuation_source, remember_prefs=remember_prefs
            )
            self.directory.hold_first(session.id, _first(request))
            return self.directory.get(session.id)
        if not request.headless:
            return self.directory.local.create(
                request,
                continuation_source=continuation_source,
                remember_prefs=remember_prefs,
            )
        if request.resume:
            raise Invalid("a headless session starts a new conversation: resume one in a terminal")
        rt = self.directory.local.resolve_runtime(request.runtime)
        starter = self.starters.get(rt.name)
        if starter is None:
            raise Conflict(f"{rt.name} cannot run headless here")
        model = normalize_model(rt.config, request.model, headless=True)
        effort = normalize_effort(rt.config, request.effort, headless=True)
        cwd = os.path.abspath(os.path.expanduser(request.cwd or self.directory.local.default_folder()))
        if not os.path.isdir(cwd):
            raise Invalid(f"not a directory: {cwd}")
        started = starter.start(cwd, request.name, model=model or None, effort=effort or None)
        prefs = self.directory.local.launch_prefs
        if remember_prefs and prefs is not None and (model is not None or effort is not None):
            prefs.save(rt.name, model=model, effort=effort)
        if (
            request.prompt or request.images
        ):  # a headless thread takes no first prompt as it starts: its first message, sent now
            try:
                self.directory.send_input(started.id, _first(request))
            except Exception as exc:  # it runs, without it: said, never dropped unsaid
                said = f"started {started.id}, but its first prompt was not sent ({exc}): send it there"
                raise Conflict(said) from exc
        return self.directory.get(started.id)

    def _check_images(self, request: CreateSession) -> None:
        """Before anything starts: whether its first message can carry pictures here, and that each is one."""
        runtime = self.directory.local.resolve_runtime(request.runtime)
        starter = self.starters.get(runtime.name)
        if not (starter is not None and starter.takes_images if request.headless else runtime.takes_first_images):
            raise Conflict(f"{runtime.config.display_label} takes no pictures with its first message here")
        for image in request.images:
            decoded(image)
