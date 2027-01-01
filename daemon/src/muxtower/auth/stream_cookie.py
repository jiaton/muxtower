"""Signed cookie that authenticates only the /v1/stream WebSocket of a same-origin app (the bundled UI).
REST routes never read it, so it cannot be used for cross-site request forgery.

`<name>.<mark>.<expires>.<signature>`. The mark is of the very token it was issued to (`TokenService.identity`): one of
a device removed, or of a key replaced, opens nothing for whichever token has that name next. It is keyed, as a shared
token is the owner's own words, which a plain digest would let whoever holds the cookie guess at. A cookie from before
there was a mark has three parts: still known as ours, and refused; the app asks for a new one at each connect."""

import base64
import hashlib
import hmac
import secrets
import time
from pathlib import Path

COOKIE_NAME = "muxtower_stream"
COOKIE_PATH = "/v1/stream"
MAX_AGE_SECONDS = 30 * 24 * 3600
PARTS = 4
MARK_CHARS = 16


class StreamCookieSigner:
    def __init__(self, state_dir: Path) -> None:
        path = state_dir / "cookie_secret"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(secrets.token_hex(32))
            path.chmod(0o600)
        self.secret = path.read_text().strip().encode()

    def _sig(self, payload: str) -> str:
        return hmac.new(self.secret, payload.encode(), hashlib.sha256).hexdigest()

    def _mark(self, identity: str) -> str:
        return self._sig(f"token {identity}")[:MARK_CHARS]

    def issue(self, device_name: str, identity: str) -> str:
        name = base64.urlsafe_b64encode(device_name.encode()).decode().rstrip("=")
        payload = f"{name}.{self._mark(identity)}.{int(time.time()) + MAX_AGE_SECONDS}"
        return f"{payload}.{self._sig(payload)}"

    def verify(self, value: str) -> str | None:
        """Device name the cookie was issued to, if the signature holds and it has not expired. Whether the token of
        that name is still the one it was issued to: `fits`."""
        parts = value.split(".")
        if len(parts) != PARTS or not self.ours(value):
            return None
        name, _, expires, _ = parts
        if int(expires) < time.time():
            return None
        return base64.urlsafe_b64decode(name + "=" * (-len(name) % 4)).decode()

    def fits(self, value: str, identity: str) -> bool:
        """Of a cookie that `verify` let through."""
        return hmac.compare_digest(value.split(".")[1].encode(), self._mark(identity).encode())

    def ours(self, value: str) -> bool:
        """Whether this daemon made it (its signature holds), expired or not, with a mark or from before: a stale cookie
        of the owner's is no guess (`security/`)."""
        payload, _, sig = value.rpartition(".")
        # As bytes: comparing text raises on a non-ASCII character, and a cookie holds what a client sent.
        return bool(payload) and hmac.compare_digest(sig.encode(), self._sig(payload).encode())
