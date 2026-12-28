"""Encrypts owner API keys at rest (AES-256-GCM).

Stored format: version byte (1) | 12-byte nonce | ciphertext+tag.
The provider key's row id is bound as associated data, so a ciphertext copied
to another row fails to decrypt.

Only the gateway should call `decrypt`, and only in memory for one request.
"""

import base64
import binascii
import os
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from sharebox.config import get_settings

_VERSION = b"\x01"
_NONCE_LEN = 12


class VaultError(Exception):
    """Raised for configuration or decryption failures. Never includes key material."""


def _load_master_key(raw: str | None = None) -> bytes:
    value = raw if raw is not None else get_settings().vault_master_key.get_secret_value()
    if not value:
        raise VaultError("VAULT_MASTER_KEY is not set")
    try:
        key = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise VaultError("VAULT_MASTER_KEY is not valid base64") from exc
    if len(key) != 32:
        raise VaultError("VAULT_MASTER_KEY must decode to 32 bytes")
    return key


def encrypt(plaintext: str, key_id: uuid.UUID, master_key: str | None = None) -> bytes:
    aes = AESGCM(_load_master_key(master_key))
    nonce = os.urandom(_NONCE_LEN)
    ct = aes.encrypt(nonce, plaintext.encode("utf-8"), key_id.bytes)
    return _VERSION + nonce + ct


def decrypt(blob: bytes, key_id: uuid.UUID, master_key: str | None = None) -> str:
    if not blob or blob[:1] != _VERSION:
        raise VaultError("Unknown ciphertext format")
    aes = AESGCM(_load_master_key(master_key))
    nonce, ct = blob[1 : 1 + _NONCE_LEN], blob[1 + _NONCE_LEN :]
    try:
        return aes.decrypt(nonce, ct, key_id.bytes).decode("utf-8")
    except InvalidTag as exc:
        raise VaultError("Could not decrypt provider key") from exc


def check_configured() -> None:
    """Fail fast at startup if the master key is missing or malformed."""
    _load_master_key()
