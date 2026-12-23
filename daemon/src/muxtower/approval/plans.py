"""Which choice of a plan the one-tap Approve picks (`approval.plan`): an owner setting the hub keeps, for every
machine. The hub tells each node as it links and when it changes (`plan_approval` event); a node whose hub never said
(an older hub) follows its own setting, and an older node ignores the event."""

from collections.abc import Callable
from typing import Any

from muxtower.config import Settings
from muxtower.nodes.client import HubClient
from muxtower.nodes.hub import Nodes
from muxtower.runtimes.spec import PlanPick
from muxtower.sessions.service import SessionService
from muxtower.settings.service import SettingsService

SETTING = "approval.plan"
EVENT = "plan_approval"


def wire_plan_approval(
    settings: Settings, hub: HubClient, nodes: Nodes, feature_settings: SettingsService, sessions: SessionService,
    publish: Callable[[str, Any], None],
) -> None:  # fmt: skip
    def pick() -> PlanPick:
        return hub.plan_approval or settings.approval.plan

    def changed(key: str, value: Any) -> None:
        if key == SETTING:
            nodes.tell_all(EVENT, {"pick": value})
            publish("sessions", None)  # a plan waiting now recommends another choice

    sessions.plan_pick = pick
    hub.plan_approval_told.append(lambda: publish("sessions", None))
    feature_settings.listeners.append(changed)
