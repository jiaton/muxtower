"""Every way a daemon answers: its listeners, LAN mode, `tailscale serve` and `public_url`. Read from its own
settings and Tailscale's state, never from a request: the path one request took says nothing of the others.

Only Funnel, as Tailscale itself says, makes a route `public`. `public_url` is whatever the owner set (`muxtower
expose tailscale` sets the tailnet address there): an origin Tailscale serves for this daemon is that one route,
and any other is `unknown`, since a sign-in gate or private DNS may stand in front of it."""

from collections.abc import Iterable
from urllib.parse import urlsplit

from muxtower.connection.classify import EVERY_INTERFACE
from muxtower.connection.serve_config import TailnetState
from muxtower.offers.models import Offer, OfferKind, Offers, Reach

LOOPBACK_HOSTS = frozenset({"localhost", "::1"})


def _is_loopback(host: str) -> bool:
    return host in LOOPBACK_HOSTS or host.startswith("127.")


def _http(host: str, port: int) -> str:
    shown = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"http://{shown}:{port}"


def _origin(url: str) -> tuple[str, str, int] | None:
    """Scheme, host (lower case, without a last dot) and port, or None when it is no URL."""
    try:
        parts = urlsplit(url.strip())
        host, port = (parts.hostname or "").rstrip("."), parts.port
    except ValueError:
        return None
    if not parts.scheme or not host:
        return None
    return parts.scheme, host.lower(), port or (443 if parts.scheme == "https" else 80)


def offers_of(
    host: str,
    port: int,
    extra_hosts: Iterable[str],
    lan: Iterable[str],
    public_url: str | None,
    tailnet: TailnetState | None,
) -> Offers:
    """`host`, `extra_hosts`: the listeners as configured; `lan`: the addresses LAN mode holds now; `tailnet`: what
    this machine's Tailscale serves to `port` (None: it could not be read)."""
    found: list[Offer] = []
    tailnet_addresses = set(tailnet.addresses) if tailnet else set()
    hosts = list(dict.fromkeys([host, *extra_hosts]))
    every = any(h in EVERY_INTERFACE for h in hosts)
    if every or any(_is_loopback(h) for h in hosts):
        local = next((h for h in hosts if _is_loopback(h)), "127.0.0.1")
        found.append(Offer(kind=OfferKind.LOOPBACK, url=_http(local, port), reach=Reach.LOCAL))
    if every:
        found.append(Offer(kind=OfferKind.NETWORK, url=None, reach=Reach.NETWORK))
    for h in hosts:
        if h in EVERY_INTERFACE or _is_loopback(h):
            continue
        kind = OfferKind.TAILSCALE if h in tailnet_addresses else OfferKind.NETWORK
        found.append(Offer(kind=kind, url=_http(h, port), reach=Reach.NETWORK))
    for address in sorted(set(lan) - set(hosts)):
        found.append(Offer(kind=OfferKind.LAN, url=_http(address, port), reach=Reach.NETWORK))
    served = set()
    for p in tailnet.ports if tailnet else ():
        url = tailnet.url(p.port) if tailnet else ""
        served.add(_origin(url))
        kind, reach = (OfferKind.FUNNEL, Reach.PUBLIC) if p.funnel else (OfferKind.TAILSCALE, Reach.NETWORK)
        found.append(Offer(kind=kind, url=url, reach=reach))
    if public_url and (origin := _origin(public_url)) and origin not in served:
        found.append(Offer(kind=OfferKind.PUBLIC_URL, url=public_url.strip().rstrip("/"), reach=Reach.UNKNOWN))
    return Offers(items=found, tailscale_read=tailnet is not None)


def without_addresses(offers: Offers) -> Offers:
    """For the muxtower command's token, which is shown no address (as `funnel_url`)."""
    return offers.model_copy(update={"items": [o.model_copy(update={"url": None}) for o in offers.items]})
