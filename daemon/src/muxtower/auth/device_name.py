"""What a device may be called as it is paired (`auth/pairing.py`, `auth/request_models.py`). A name from before a rule
stays, and is revoked like any other (`auth/routes.py`)."""

from muxtower.nodes.direct import TOKEN_PREFIX
from muxtower.sessions.name_rules import CONTROLS


def allowed_name(value: str) -> str:
    """The name without the blanks around it; ValueError, in words for whoever pairs, for one no device may have."""
    name = value.strip()
    if not name:
        raise ValueError("a device name needs a visible character")
    if CONTROLS.search(name) or "\t" in name:
        raise ValueError("a device name holds no control characters or line breaks")
    if name in (".", ".."):  # a browser shortens a path that ends so: the app could not revoke it
        raise ValueError('a device name cannot be "." or ".."')
    if name.startswith(TOKEN_PREFIX):  # the names of tokens a node makes for its hub's devices
        raise ValueError(f'a device name cannot begin with "{TOKEN_PREFIX}"')
    return name
