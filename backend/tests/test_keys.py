import logging
import uuid

import httpx
import pytest
import respx
from sqlalchemy import select

from conftest import signup
from sharebox.core import vault
from sharebox.db import get_session
from sharebox.models import AuditLog, ProviderKey

ANTHROPIC_KEY = "sk-ant-api03-" + "Z" * 40 + "WXYZ"
MODELS_URL = "https://api.anthropic.com/v1/models"


async def _rows(model, *where):
    async for db in get_session():
        return list((await db.execute(select(model).where(*where))).scalars())


async def _add(client, key=ANTHROPIC_KEY, label="Work key", provider="anthropic"):
    return await client.post("/api/keys", json={"provider": provider, "label": label, "api_key": key})


@pytest.fixture
def provider_ok():
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(MODELS_URL).mock(return_value=httpx.Response(200, json={"data": []}))
        yield route


async def test_requires_sign_in(client):
    assert (await client.get("/api/keys")).status_code == 401
    assert (await _add(client)).status_code == 401


async def test_add_key_stores_encrypted_and_shows_last4_only(client, provider_ok, caplog):
    await signup(client)
    caplog.set_level(logging.DEBUG)

    r = await _add(client, key=f"  {ANTHROPIC_KEY}\n")  # surrounding whitespace is trimmed
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["last4"] == "WXYZ" and body["provider"] == "anthropic" and body["label"] == "Work key"
    assert ANTHROPIC_KEY not in r.text
    assert provider_ok.called

    listed = await client.get("/api/keys")
    assert [k["id"] for k in listed.json()] == [body["id"]]
    assert ANTHROPIC_KEY not in listed.text

    (row,) = await _rows(ProviderKey, ProviderKey.id == uuid.UUID(body["id"]))
    assert ANTHROPIC_KEY.encode() not in row.encrypted_key
    assert vault.decrypt(row.encrypted_key, row.id) == ANTHROPIC_KEY

    assert ANTHROPIC_KEY not in caplog.text  # hard rule 2: never in logs

    (audit,) = await _rows(AuditLog, AuditLog.target_id == row.id)
    assert audit.action == "provider_key.added" and ANTHROPIC_KEY not in str(audit.details)


async def test_subscription_token_rejected_without_calling_provider(client, provider_ok):
    await signup(client)
    token = "sk-ant-oat01-" + "Q" * 40
    r = await _add(client, key=token)
    assert r.status_code == 422
    assert "subscription" in r.json()["detail"]
    assert token not in r.text
    assert not provider_ok.called
    assert await _rows(ProviderKey) == []


@respx.mock
async def test_rejected_key_is_not_stored(client):
    await signup(client)
    respx.get(MODELS_URL).mock(
        return_value=httpx.Response(401, json={"error": {"message": f"invalid x-api-key {ANTHROPIC_KEY}"}})
    )
    r = await _add(client)
    assert r.status_code == 422 and "Anthropic rejected this key" in r.json()["detail"]
    assert ANTHROPIC_KEY not in r.text  # provider body (which echoes the key) is never passed through
    assert await _rows(ProviderKey) == []


@respx.mock
async def test_unreachable_provider(client):
    await signup(client)
    respx.get(MODELS_URL).mock(side_effect=httpx.ConnectTimeout("slow"))
    r = await _add(client)
    assert r.status_code == 502 and "Couldn't reach Anthropic" in r.json()["detail"]
    assert await _rows(ProviderKey) == []


async def test_validation_error_does_not_echo_key(client):
    await signup(client)
    r = await _add(client, provider="not-a-provider")
    assert r.status_code == 422
    assert ANTHROPIC_KEY not in r.text


async def test_delete_wipes_ciphertext(client, provider_ok):
    await signup(client)
    kid = (await _add(client)).json()["id"]
    assert (await client.delete(f"/api/keys/{kid}")).status_code == 204
    assert (await client.get("/api/keys")).json() == []
    (row,) = await _rows(ProviderKey, ProviderKey.id == uuid.UUID(kid))
    assert row.status == "deleted" and row.encrypted_key is None and row.deleted_at is not None
    actions = sorted(a.action for a in await _rows(AuditLog, AuditLog.target_id == row.id))
    assert actions == ["provider_key.added", "provider_key.deleted"]
    assert (await client.delete(f"/api/keys/{kid}")).status_code == 404


async def test_owners_cannot_see_or_delete_each_others_keys(client, make_client, provider_ok):
    await signup(client)
    kid = (await _add(client)).json()["id"]

    other = await make_client()
    await signup(other, email="guest@example.com", name="Guest")
    assert (await other.get("/api/keys")).json() == []
    assert (await other.delete(f"/api/keys/{kid}")).status_code == 404
    assert len((await client.get("/api/keys")).json()) == 1
