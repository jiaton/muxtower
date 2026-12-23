"""Every way a daemon answers (`connection/offers.py` reads them from its own settings and Tailscale), and how its
hub keeps what a node says of them. Kept apart from `connection/`, the request's labels, which nothing outside it
reads (`tests/test_connection_spoofing.py`): an offer never comes from a request."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, ValidationError

MAX_TOLD = 32  # routes kept from a node
MAX_URL = 300


class Reach(StrEnum):
    """Who else could take this path. Never "private": only the app can say that (it knows the address it used)."""

    LOCAL = "local"
    NETWORK = "network"
    PUBLIC = "public"
    UNKNOWN = "unknown"


class OfferKind(StrEnum):
    """A way this daemon answers, from its own settings and Tailscale, never from a request."""

    LOOPBACK = "loopback"  # this computer only
    NETWORK = "network"  # a listener on another address, or on every interface
    LAN = "lan"  # LAN mode's own listener
    TAILSCALE = "tailscale"  # `tailscale serve` on the tailnet, or a listener on a tailnet address
    FUNNEL = "funnel"  # `tailscale serve` with Funnel on: the internet too
    PUBLIC_URL = "public_url"  # the address the owner set as `public_url` (a tunnel, a proxy…)


class Offer(BaseModel):
    kind: OfferKind
    url: str | None = Field(description="where it answers; null: every interface, no one address to name")
    reach: Reach = Field(description="who else could take it; `unknown` for `public_url`, which may be anything")


class Offers(BaseModel):
    """Every way a daemon answers, whichever one a request took."""

    items: list[Offer]
    tailscale_read: bool = Field(
        description="false: Tailscale could not be read there (or is not installed), so a tailnet or Funnel route may "
        "be missing: never read the list as complete"
    )


def told(data: Any) -> Offers | None:
    """A node's `offers` event, as its hub keeps it: what cannot be read is dropped one entry at a time (a newer
    node may name a kind this one does not know), never the rest. None: nothing readable at all. Never logged."""
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return None
    items: list[Offer] = []
    for raw in data["items"][:MAX_TOLD]:
        try:
            offer = Offer.model_validate(raw)
        except ValidationError:
            continue
        if offer.url is None or len(offer.url) <= MAX_URL:
            items.append(offer)
    return Offers(items=items, tailscale_read=data.get("tailscale_read") is True)


def without_addresses(offers: Offers) -> Offers:
    """For the muxtower command's token, which is shown no address (as `funnel_url`): this daemon's, or a node's."""
    return offers.model_copy(update={"items": [o.model_copy(update={"url": None}) for o in offers.items]})
