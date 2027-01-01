from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from muxtower.notify.models import Subscribe, Subscription


class StoredSubscription(Subscription):
    endpoint: str
    p256dh: str
    auth: str
    device: str | None = None  # the paired device that registered it


class SubscriptionRepository(Protocol):
    def upsert(self, sub_id: str, body: Subscribe, device: str, still: Callable[[], bool]) -> bool:
        """Written only while `still` (the device's token is there), asked in the same transaction. Whether it was."""
        ...

    def list(self) -> list[StoredSubscription]: ...
    def delete(self, sub_id: str) -> bool: ...
    def keep_only(self, paired: Callable[[str], bool]) -> int:
        """Drops those of a device that is not `paired`, and of none. How many."""
        ...


# refused: not taken, for certain. unknown: it may have been.
SendResult = Literal["sent", "gone", "refused", "unknown"]


@dataclass(frozen=True)
class Reached:
    """What became of one push to every device: how many took it, how many may have, and how many have notifications on
    after it."""

    took: int
    doubt: int
    left: int


class PushSender(Protocol):
    def send(self, sub: StoredSubscription, payload: str) -> SendResult:
        """Report push-service acceptance, an expired subscription, or a failed attempt (which may have got through)."""
        ...


NotificationHistory = dict[str, dict[str, float]]


class ShownStore(Protocol):
    """Where the notifications out there are kept over a restart (`PushService`)."""

    def load(self) -> tuple[NotificationHistory, NotificationHistory]: ...
    def save(self, shown: NotificationHistory, retry: NotificationHistory) -> None: ...
