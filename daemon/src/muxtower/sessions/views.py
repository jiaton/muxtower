"""How a session muxtower runs is shown: what its record, live state and runtime make of it."""

from typing import TYPE_CHECKING

from muxtower.hooks.harnesses import harness
from muxtower.runtimes.models import ATTENTION_STATES, PANEL, AgentState, Queue
from muxtower.sessions.interrupted import interrupted_view
from muxtower.sessions.launch import mode_of
from muxtower.sessions.merged import deeper
from muxtower.sessions.models import Capabilities, Session
from muxtower.sessions.naming import as_seen, chosen
from muxtower.sessions.pane_threads import note_of
from muxtower.sessions.ports import SessionRecord, SessionSource
from muxtower.sessions.skipping import skippable
from muxtower.side_chat.adapters import ADAPTERS
from muxtower.side_chat.identity import side_key

if TYPE_CHECKING:
    from muxtower.runtimes.spec import Runtime
    from muxtower.sessions.service import SessionService


def session_view(svc: "SessionService", record: SessionRecord) -> Session:
    """A session muxtower started or adopted, as listed: its state merged from hooks and screen."""
    runtime = svc.runtime_of(record)
    account = record.account.label if record.account else None
    if record.account and runtime and svc.accounts:
        account = svc.accounts.display(runtime.config, record.account)
    if record.interrupted_at:
        return interrupted_view(record).model_copy(update={"account": account})
    live = svc.live_of(record.id)
    eff = svc.effective(record)
    if eff.pending is not None and runtime is not None and eff.pending.options and not eff.pending.more_choices:
        eff.pending.recommended = runtime.choose_option(eff.state, eff.pending.options, svc.plan_pick())
    pending = eff.pending
    if pending is not None and runtime is not None and eff.matched_rule and pending.kind != PANEL:
        if not runtime.deny_keys(eff.matched_rule):
            pending = pending.model_copy(update={"can_deny": False})
    if pending is not None and runtime is not None and skippable(runtime, live, eff):
        pending = pending.model_copy(update={"can_skip": True})
    if pending is not None and live.shared:
        pending = pending.model_copy(update={"note": note_of(live)})
    elif pending is not None and live.trust_note and eff.state == AgentState.NEEDS_TRUST:
        pending = pending.model_copy(update={"note": live.trust_note})
    activity = record.activity_at or record.created_at
    fork = ADAPTERS.get(runtime.config.side_fork) if runtime else None
    side = side_key(record) if fork else None
    mode = mode_of(record.launch_args, runtime.config) if runtime else None
    hooks, word = harness(runtime.config.hooks) if runtime else None, live.mode_word
    still_in_it = hooks.still_in(mode, word) if hooks and mode and word else None
    shown = Session(
        id=record.id,
        name=chosen(record, live.title, as_seen(record, live.title, live.title_origin))[0],
        agent_name=live.title,
        permission_mode=mode,
        left_mode=still_in_it is False,
        runtime=record.runtime,
        account_id=record.account.id if record.account else None,
        account=account,
        cwd=record.cwd,
        working_dir=deeper(record.cwd, live.works_in) if live.works_in else None,
        source=record.source,
        tmux_socket=record.pane.socket,
        tmux_session=record.tmux_session,
        tmux_pane=record.pane.pane_id,
        remote_id=live.remote_id or live.linked_id,
        alt_screen=live.alt_screen,
        terminal_attached=live.attached,
        in_background=live.in_background,
        login_terminal=record.login_terminal,
        may_be_blocked=live.may_be_blocked,
        suggestion=live.suggestion,
        queue=live.queue if eff.state == AgentState.BUSY else Queue.NONE,
        background_tasks=list(live.background_tasks),
        capabilities=Capabilities(
            screen=True,
            # its transcript, or its server's (offered from its launch on: empty until its first message)
            conversation=not live.conflict
            and (live.transcript is not None or live.linked_id is not None or _offered(svc, record, runtime)),
            keys=[],
            resize=True,
            rename=True,
            terminate=record.source == SessionSource.LAUNCHED,
            archive=True,
            images=True,  # saved here and pasted in as their paths
            holds_dialog_input=bool(runtime and runtime.has_dialogs and runtime.holds_input(eff.matched_rule)),
            bang_commands=bool(runtime and runtime.config.bang_commands),
            shell_prefixes=list(runtime.config.shell_prefixes) if runtime else [],
            submit_checked=bool(runtime and runtime.config.submit is not None),
            left_backgrounds=bool(runtime and runtime.config.left_backgrounds),
            digits_pick=bool(runtime and runtime.config.approve.digits_pick),
            linked_thread=bool(runtime and runtime.config.linked_thread),
            # bound to Remote Control (the monitor's id); a linked server's session is not
            remote_control=live.remote_id is not None and not (runtime and runtime.config.linked_thread),
            # its TOML steps, or a linked server's own abort while its link is up
            interrupt=bool(runtime and (runtime.config.interrupt or (live.linked and runtime.config.server))),
            side_chat=side,
            side_chat_cost_note=True if side and fork and fork.cost_note else None,
            fresh_start=bool(svc.fresh_starts and svc.fresh_starts.offered(record)),
            resumes_limit=bool(runtime and (runtime.resumes_in_pane or live.linked) and not record.login_terminal),
        ),  # fmt: skip
        fresh_start=svc.fresh_starts.phase(record.id) if svc.fresh_starts else None,
        state=eff.state,
        state_source=eff.source,
        matched_rule=eff.matched_rule,
        needs_attention=eff.state in ATTENTION_STATES,
        pending=pending,
        last_message=None if live.conflict else live.last_message,
        auto_approve=record.auto_approve,
        can_auto_approve=not live.shared and bool(runtime and runtime.config.auto_approve_states),
        created_at=record.created_at,
        updated_at=max(activity, live.updated_at or activity),
        conversed_at=record.conversed_at,
        owner_wrote_at=record.owner_wrote_at if _tells_prompts(record, runtime) else None,
    )
    return _without_terminal(shown, record) if live.terminal_closed else shown


def _without_terminal(shown: Session, record: SessionRecord) -> Session:
    """Its pane is gone, its agent runs on (`left_running.py`): to read and to archive, nothing goes in."""
    can = shown.capabilities
    left = Capabilities(
        screen=False, resize=False, keys=[], conversation=can.conversation or record.agent_id is not None,
        rename=can.rename, terminate=can.terminate, archive=True, remote_control=can.remote_control,
        linked_thread=can.linked_thread,
    )  # fmt: skip
    gone = {"tmux_pane": None, "pending": None, "suggestion": None, "can_auto_approve": False}
    return shown.model_copy(update={"terminal_closed": True, "capabilities": left, **gone})


def _tells_prompts(record: SessionRecord, runtime: "Runtime | None") -> bool:
    """Whether its agent says each prompt that goes in, also one typed in its terminal."""
    submit = runtime.config.submit if runtime else None
    return record.hook_token_hash is not None and submit is not None and "UserPromptSubmit" in submit.hook_events


def _offered(svc: "SessionService", record: SessionRecord, runtime: "Runtime | None") -> bool:
    """A pane whose runtime runs its own server ([server]) offers its conversation while linked or about to be."""
    return bool(runtime and runtime.config.server and svc.linker and svc.linker.offers_conversation(record.id))
