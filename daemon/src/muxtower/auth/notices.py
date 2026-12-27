"""What the owner is told of the `muxtower` command where no device allowed it first: what it does at once on a joined
computer (on the hub, and on this computer's own devices), and every use of a pairing code it made. A notice, never in
the way: started before the thing is done, waited for `TELL_SECONDS` at most; one that fails is a line in the log."""

import logging
import threading
import time
from collections.abc import Callable

from muxtower.auth.confirm import CliAction

logger = logging.getLogger("muxtower")

TELL_SECONDS = 1.5
HELP = "If that was not you: https://github.com/jiaton/muxtower/blob/main/docs/security.md#remove-an-unknown-device"
ASKED = {
    CliAction.PAIR_CODE: "make a pairing code",
    CliAction.JOIN_HUB: "join a hub",
    CliAction.LEAVE_HUB: "leave its hub",
    CliAction.REVOKE_DEVICE: "revoke a device",
}


class CommandNotices:
    def __init__(self, here: Callable[[str, str], object], hub: Callable[[str], object], name: Callable[[], str]):
        self.here = here  # (title, text): a Todo item on this computer and a push to its devices
        self.hub = hub  # the same on the hub
        self.name = name  # this computer's, as its hub knows it

    def at_once(self, action: CliAction) -> None:
        """No device, address or code is named. A code is told here once it is used."""
        name = self.name()
        text = f"The muxtower command on {name} asked to {ASKED[action]}, and no device was asked to allow it. {HELP}"
        tells = [lambda: self.hub(text)]
        if action is not CliAction.PAIR_CODE:
            tells.append(lambda: self.here(f"The muxtower command was used on {name}", text))
        self._tell(tells)

    def code_used(self) -> None:
        name = self.name()
        text = f"A pairing code the muxtower command on {name} made was used, by a device or a computer. {HELP}"
        self._tell([lambda: self.here(f"A pairing code was used on {name}", text)])

    def _tell(self, tells: list[Callable[[], object]]) -> None:
        def run(tell: Callable[[], object]) -> None:
            try:
                tell()
            except Exception as exc:  # noqa: BLE001 - see above
                logger.warning(
                    "could not tell the owner what the muxtower command did: %s: %s", type(exc).__name__, exc
                )

        until = time.monotonic() + TELL_SECONDS
        threads = [threading.Thread(target=run, args=(tell,), daemon=True) for tell in tells]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(max(0.0, until - time.monotonic()))
