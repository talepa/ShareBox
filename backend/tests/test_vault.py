import base64
import uuid

import pytest

from sharebox.core import vault

SECRET = "sk-ant-api03-THIS-IS-A-TEST-KEY-1234"


def test_roundtrip():
    kid = uuid.uuid4()
    blob = vault.encrypt(SECRET, kid)
    assert vault.decrypt(blob, kid) == SECRET


def test_ciphertext_does_not_contain_plaintext_and_is_randomised():
    kid = uuid.uuid4()
    a, b = vault.encrypt(SECRET, kid), vault.encrypt(SECRET, kid)
    assert SECRET.encode() not in a
    assert a != b  # fresh nonce every time


def test_ciphertext_bound_to_row_id():
    blob = vault.encrypt(SECRET, uuid.uuid4())
    with pytest.raises(vault.VaultError) as exc:
        vault.decrypt(blob, uuid.uuid4())
    assert SECRET not in str(exc.value)


def test_wrong_master_key_fails():
    kid = uuid.uuid4()
    blob = vault.encrypt(SECRET, kid)
    other = base64.b64encode(b"x" * 32).decode()
    with pytest.raises(vault.VaultError):
        vault.decrypt(blob, kid, master_key=other)


@pytest.mark.parametrize("bad", ["", "not base64!!", base64.b64encode(b"short").decode()])
def test_bad_master_key_rejected(bad):
    with pytest.raises(vault.VaultError):
        vault.encrypt(SECRET, uuid.uuid4(), master_key=bad)
