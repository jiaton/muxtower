"""Starting a session: in a tmux session of muxtower's own, or without a terminal in a source that runs
its runtime so (`HeadlessStarter`: Codex in muxtower's own app-server)."""

import shutil
from typing import Protocol

from muxtower.errors import Conflict, ConflictCode, Invalid
from muxtower.runtimes.models import EffortInfo, ModeInfo, ModelInfo, RuntimeInfo
from muxtower.sessions.directory import SessionDirectory
from muxtower.sessions.launch import args_set, normalize_effort, normalize_model
from muxtower.sessions.launch_prefs import LaunchPref, remember_pick
from muxtower.sessions.models import CreateSession, Session
from muxtower.sessions.ports import HeadlessStarter
from muxtower.sessions.start_folder import StartFolder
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
        out: list[RuntimeInfo] = []
        for rt in local.runtimes.values():
            pref, headless = prefs.get(rt.name, LaunchPref()), rt.name in self.starters
            efforts = [EffortInfo(id=e.id, label=e.label) for e in rt.config.effort_levels]
            if not rt.config.effort_args and not headless:
                efforts = []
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
                    supports_model=bool(rt.config.model_args) or headless,
                    model_options=rt.config.model_options,
                    effort_options=rt.config.effort_options,
                    args_set=args_set(rt.config, local.launch_defaults(rt.name)[1]),
                    models=[ModelInfo(id=m.id, label=m.label) for m in rt.config.models],
                    default_model=pref.model or None,
                    effort_levels=efforts,
                    default_effort=pref.effort if pref.effort in {e.id for e in efforts} else None,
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
            message = self.directory.held_message(_first(request))  # nothing starts that its pictures would miss
            try:
                session = self.directory.local.create(
                    bare, continuation_source=continuation_source, remember_prefs=remember_prefs
                )
            except BaseException:
                self.directory.drop_message(message)
                raise
            self.directory.hold_first(session.id, message)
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
        folder = StartFolder(request.cwd, self.directory.local.default_folder(), create=bool(request.create_cwd))
        folder.create()
        started = starter.start(folder.path, request.name, model=model or None, effort=effort or None)
        prefs = self.directory.local.launch_prefs
        if remember_prefs and prefs is not None:
            remember_pick(prefs.save, rt.name, model, effort)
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
