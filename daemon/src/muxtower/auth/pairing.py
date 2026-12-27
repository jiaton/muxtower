"""One-time pairing codes. A code is shown (QR or text) to a new device, which redeems it once for its
own device token. Codes are stored hashed, expire quickly, and claims are rate limited per client (IPv6: per /64),
asking for codes per device token."""

import hashlib
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from muxtower.auth.device_name import allowed_name
from muxtower.auth.limits import Windows
from muxtower.auth.models import ClaimResult, PairCode
from muxtower.auth.ports import CLI_TOKEN_NAME
from muxtower.auth.service import TokenService
from muxtower.config import PairingMode, PairingSettings
from muxtower.errors import Invalid, Unauthorized
from muxtower.infra.db import Database
from muxtower.security.models import FailureKind, NotAGuess
from muxtower.security.windows import address_key

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I
CLAIMS_PER_MINUTE = 10
# Codes one token may ask for (`POST /v1/pair/codes`); the app asks for one per daemon each time a device is added. It
# slows a stolen token, no more: each code claimed gives another token with a limit of its own, and only claims per
# address slow that. An agent can use up the command's hour (it can read that token): the owner still pairs from the
# app, and where no device is paired yet, a restart of the daemon clears it (kept in memory).
CODES_PER_MINUTE = 10
CODES_PER_HOUR = 30


def normalize(code: str) -> str:
    return "".join(c for c in code.upper() if c in ALPHABET)


def new_code() -> str:
    """A code as a device types it: eight letters and digits, shown in two fours."""
    raw = "".join(secrets.choice(ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def _hash(code: str) -> str:
    return hashlib.sha256(normalize(code).encode()).hexdigest()


class PairingService:
    def __init__(self, db: Database, tokens: TokenService, settings: PairingSettings, daemon_name: str) -> None:
        self.db = db
        self.tokens = tokens
        self.settings = settings
        self.daemon_name = daemon_name
        # A code the command made is used: whether its others end with it (`auth/latch.py`), and the word to the owner.
        self.ends_others: Callable[[], bool] = lambda: False
        self.command_code_used: Callable[[], None] = lambda: None
        self._attempts = Windows(60, CLAIMS_PER_MINUTE)
        self._codes = (Windows(3600, CODES_PER_HOUR), Windows(60, CODES_PER_MINUTE))
        self._codes_lock = threading.Lock()

    def take_code(self, asked_by: str) -> None:
        """Counts a code asked for by this token (its name: the command's and the shared one have the same id), or
        TooManyRequests with the wait of the window that is full, and counted in neither. Only the route asks: the code
        an Allow makes for its own daemon (`requests.py`) is never refused halfway."""
        now = time.monotonic()
        with self._codes_lock:
            for window in self._codes:
                window.check(asked_by, now, "pairing codes asked for")
            for window in self._codes:
                window.take(asked_by, now, "pairing codes asked for")

    def create_code(self, created_by: str, code: str | None = None) -> PairCode:
        """A code that works from now: a new one, or `code`, shown before it worked (`auth/confirm.py`). Written only
        while its maker is there, looked up in the statement that writes it: whichever comes first, a revocation (which
        deletes the maker's codes) leaves none behind. Unauthorized once the maker is gone, as its token is told."""
        shown = code or new_code()
        raw = normalize(shown)
        expires = datetime.now(UTC) + timedelta(seconds=self.settings.code_ttl_seconds)
        with self.db.connect() as conn:
            conn.execute("DELETE FROM pair_codes WHERE expires_at < ?", (datetime.now(UTC).isoformat(),))
            made = conn.execute(
                """INSERT INTO pair_codes (code_hash, created_by, expires_at)
                   SELECT ?, ?, ? WHERE ? OR EXISTS (SELECT 1 FROM device_tokens WHERE name = ?)""",
                (_hash(raw), created_by, expires.isoformat(), self.tokens.known(created_by), created_by),
            ).rowcount
        if not made:
            raise Unauthorized("missing or invalid bearer token", FailureKind.DEVICE_TOKEN)
        return PairCode(code=f"{raw[:4]}-{raw[4:]}", expires_at=expires)

    def redeem(self, code: str, client: str) -> str:
        """Uses the code up, for whatever joins with it (a device here, or a node: `nodes/hub.py`): who made it."""
        # Monotonic: a wall clock set back would hold an address for as long.
        self._attempts.take(address_key(client), time.monotonic(), "pairing attempts")
        now = datetime.now(UTC).isoformat()
        with self.db.connect() as conn:
            # Single statement: two devices racing for one code cannot both win.
            used = conn.execute(
                """UPDATE pair_codes SET used_at = ?
                   WHERE code_hash = ? AND used_at IS NULL AND expires_at > ?""",
                (now, _hash(code), now),
            ).rowcount
            made = conn.execute("SELECT created_by FROM pair_codes WHERE code_hash = ?", (_hash(code),)).fetchone()
            by_command = bool(used) and made[0] == CLI_TOKEN_NAME
            if by_command and self.ends_others():
                conn.execute("DELETE FROM pair_codes WHERE created_by = ? AND used_at IS NULL", (CLI_TOKEN_NAME,))
        if not used:
            kind = FailureKind.PAIR_CODE if normalize(code) else NotAGuess.NO_CREDENTIAL
            raise Unauthorized("pairing code is wrong, used, or expired", kind)
        if by_command:
            self.command_code_used()  # before what redeems it gets its key
        return str(made[0]) if made else ""

    def claim(self, code: str, device_name: str, client: str) -> tuple[ClaimResult, str]:
        """The device's token, and who made the code it redeemed (a device's name, or the command's). Invalid, with
        the code still good, for a name no device may have."""
        try:
            name = allowed_name(device_name)
        except ValueError as exc:
            raise Invalid(str(exc)) from exc
        made_by = self.redeem(code, client)
        if self.settings.mode == PairingMode.SHARED:
            if not self.settings.shared_token:
                raise Invalid("pairing.mode is 'shared' but pairing.shared_token is not set")
            shared = ClaimResult(token=self.settings.shared_token, device_name="shared", daemon_name=self.daemon_name)
            return shared, made_by
        device, token = self.tokens.create(self.tokens.unique_name(name))
        return ClaimResult(token=token, device_name=device.name, daemon_name=self.daemon_name), made_by
