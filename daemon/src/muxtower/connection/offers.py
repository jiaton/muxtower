"""Every way a daemon answers: its listeners, LAN mode, `tailscale serve` and `public_url`. Read from its own
settings and Tailscale's state, never from a request: the path one request took says nothing of the others.

Only Funnel, as Tailscale itself says, makes a route `public`. `public_url` is whatever the owner set (`muxtower
expose tailscale` sets the tailnet address there): an origin Tailscale serves for this daemon is that one route,
and any other is `unknown`, since a sign-in gate or private DNS may stand in front of it."""

import ipaddress
from collections.abc import Iterable
from urllib.parse import urlsplit

from muxtower.auth.request_source import PRIVATE, TAILNET
from muxtower.connection.classify import EVERY_INTERFACE
from muxtower.connection.serve_config import TailnetState
from muxtower.offers.models import Offer, OfferKind, Offers, Reach

LOOPBACK_HOSTS = frozenset({"localhost", "::1"})


def _is_loopback(host: str) -> bool:
    return host in LOOPBACK_HOSTS or host.startswith("127.")


def _http(host: str, port: int) -> str:
    shown = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"http://{shown}:{port}"


def _reach(host: str) -> Reach:
    """A listener's address: `network` only inside the private or tailnet ranges. A global address or a name may be
    on the internet, or behind a firewall: who reaches it can't be told here."""
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return Reach.UNKNOWN
    return Reach.NETWORK if any(ip in net for net in (*PRIVATE, *TAILNET)) else Reach.UNKNOWN


def _shown(url: str) -> str | None:
    """`public_url` as it is offered: scheme, host, port and path, never userinfo, a query or a fragment; None when it
    names no scheme or host, or a bad port."""
    try:
        parts = urlsplit(url.strip())
        host, port = parts.hostname, parts.port
    except ValueError:
        return None
    if not parts.scheme or not host:
        return None
    netloc = (f"[{host}]" if ":" in host else host) + (f":{port}" if port else "")
    return f"{parts.scheme}://{netloc}{parts.path}".rstrip("/")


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
        found.append(Offer(kind=OfferKind.NETWORK, url=None, reach=Reach.UNKNOWN))  # a public address among them?
    for h in hosts:
        if h in EVERY_INTERFACE or _is_loopback(h):
            continue
        kind = OfferKind.TAILSCALE if h in tailnet_addresses else OfferKind.NETWORK
        found.append(Offer(kind=kind, url=_http(h, port), reach=_reach(h)))
    for address in sorted(set(lan) - set(hosts)):
        found.append(Offer(kind=OfferKind.LAN, url=_http(address, port), reach=_reach(address)))
    served = set()
    for p in tailnet.ports if tailnet else ():
        url = tailnet.url(p.port) if tailnet else ""
        served.add(_origin(url))
        kind, reach = (OfferKind.FUNNEL, Reach.PUBLIC) if p.funnel else (OfferKind.TAILSCALE, Reach.NETWORK)
        found.append(Offer(kind=kind, url=url, reach=reach))
    shown = _shown(public_url) if public_url else None
    if shown and (origin := _origin(shown)) and origin not in served:
        found.append(Offer(kind=OfferKind.PUBLIC_URL, url=shown, reach=Reach.UNKNOWN))
    return Offers(items=found, tailscale_read=tailnet is not None)
