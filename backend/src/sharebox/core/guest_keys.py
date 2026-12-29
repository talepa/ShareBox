"""Guest keys (sk-share-…) and invite tokens.

Both are 256-bit random values. Only their SHA-256 is stored, so the database alone can't
be used to call the gateway or claim an invite.
"""

import secrets

from sharebox.core.security import hash_token

GUEST_KEY_PREFIX = "sk-share-"
INVITE_PREFIX = "inv_"


def new_guest_key() -> tuple[str, str, str]:
    """Return (full key, sha256 hex, display prefix)."""
    key = GUEST_KEY_PREFIX + secrets.token_urlsafe(32)
    return key, hash_token(key), key[: len(GUEST_KEY_PREFIX) + 4]


def new_invite_token() -> tuple[str, str]:
    """Return (token for the link, sha256 hex)."""
    token = INVITE_PREFIX + secrets.token_urlsafe(32)
    return token, hash_token(token)
