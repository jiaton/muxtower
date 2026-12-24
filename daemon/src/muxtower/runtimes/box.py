"""What an agent's input box is known to hold, before anything is typed into it (`Runtime.box_state`)."""

from enum import Enum
from typing import TYPE_CHECKING


class BoxState(Enum):
    """Never taken for a yes or a no: NOT_KNOWN is neither, so a plain `if` on one is an error. mypy says so
    (`truthy-bool`, as it does not see `__bool__` below), and so does running it."""

    EMPTY = "empty"  # it shows for certain, with nothing typed in it
    TAKEN = "taken"  # it holds text: a draft, a message not sent
    SHELL = "shell"  # it is in the agent's shell mode, empty or not: what is typed there runs as a command
    DISABLED = "disabled"  # it shows, and takes no message now (`SubmitConfig.disabled`)
    NOT_KNOWN = "not known"  # not seen: something else is drawn there, a pattern ran out of time, no capture

    if not TYPE_CHECKING:

        def __bool__(self) -> bool:
            raise TypeError("a BoxState is compared by name: not known is neither yes nor no")
