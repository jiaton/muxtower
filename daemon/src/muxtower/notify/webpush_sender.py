"""Web Push via pywebpush with a VAPID key pair kept in the state directory."""

import base64
import logging
import ssl
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pywebpush import WebPushException, webpush
from requests import Session
from requests.exceptions import ConnectionError, ConnectTimeout, RequestException, SSLError
from urllib3.exceptions import MaxRetryError, NewConnectionError

from muxtower.notify.ports import SendResult, StoredSubscription

logger = logging.getLogger("muxtower.push")
FALLBACK_SUBJECT = "mailto:muxtower@localhost"
TIMEOUT = 10  # seconds to connect, and then for each wait for its answer: one that hangs holds up all who push


def subject(contact: str | None, public_url: str | None) -> str:
    """The VAPID `sub`: the configured contact, else this daemon's public HTTPS address. Push services may
    check it: Apple's refuses a placeholder (403 BadJwtToken), so iPhones get nothing without one."""
    if contact:
        return contact
    if public_url and public_url.startswith("https://"):
        return public_url.rstrip("/")
    logger.warning("no push_contact or https public_url: pushes to iPhones and iPads will be refused")
    return FALLBACK_SUBJECT


class _Calls(Session):
    """Knows whether the push service was called at all: what the library raises before that sent nothing."""

    called = False

    def post(self, *args: Any, **more: Any) -> Any:
        self.called = True
        return super().post(*args, **more)


def _nothing_sent(exc: Exception) -> bool:
    """Of a call without an answer: whether the push service cannot have it, for certain. Anything not named here, above
    all an answer that did not come in time or a connection that broke, leaves it open."""
    if isinstance(exc, ConnectTimeout):
        return True
    cause = exc.args[0] if isinstance(exc, ConnectionError) and exc.args else None
    reason = cause.reason if isinstance(cause, MaxRetryError) else None
    if isinstance(exc, SSLError):
        return reason is not None and any(isinstance(a, ssl.SSLCertVerificationError) for a in reason.args)
    return isinstance(reason, NewConnectionError)  # refused, no way there, or a name that does not resolve


class WebPushSender:
    def __init__(self, state_dir: Path, subject: str = FALLBACK_SUBJECT) -> None:
        self.key_path = state_dir / "vapid_private.pem"
        self.subject = subject
        self._ensure_key()

    def _ensure_key(self) -> None:
        if self.key_path.exists():
            return
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        self.key_path.write_bytes(pem)
        self.key_path.chmod(0o600)

    @property
    def public_key(self) -> str:
        key = serialization.load_pem_private_key(self.key_path.read_bytes(), password=None)
        assert isinstance(key, ec.EllipticCurvePrivateKey)
        raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    def send(self, sub: StoredSubscription, payload: str) -> SendResult:
        calls = _Calls()
        try:
            webpush(
                subscription_info={
                    "endpoint": sub.endpoint,
                    "keys": {"p256dh": sub.p256dh, "auth": sub.auth},
                },
                data=payload,
                vapid_private_key=str(self.key_path),
                vapid_claims={"sub": self.subject},
                ttl=3600,
                timeout=TIMEOUT,
                requests_session=calls,
            )
        except Exception as exc:  # noqa: BLE001 - one device's trouble never keeps it from the others
            status = None
            if isinstance(exc, WebPushException) and exc.response is not None:
                status = exc.response.status_code
            if status in (404, 410):
                return "gone"
            certain = status is not None or not calls.called or _nothing_sent(exc)
            how = "failed" if certain else "may have failed"
            # Any other is a fault of ours. Not of those two: their words can hold the device's address.
            ours = not isinstance(exc, WebPushException | RequestException)
            logger.warning("push to subscription %s %s: %s", sub.id, how, status or type(exc).__name__, exc_info=ours)
            return "refused" if certain else "unknown"
        finally:
            calls.close()
        return "sent"
