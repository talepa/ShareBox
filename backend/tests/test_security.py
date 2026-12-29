"""Hardening (Milestone 7): rate limits, ownership and sign-in on every route, production checks,
and nothing secret in responses or logs."""

import asyncio
import logging
import uuid

import pytest
from sqlalchemy import text

from conftest import OWNER_SECRETS, add_key_direct, make_grant, settled, signup
from sharebox.api.main import create_app
from sharebox.config import Settings, UnsafeConfig, check_production
from sharebox.core import ratelimit
from sharebox.db import new_session

PASSWORD = "correct horse battery"
TERMS = {"budget_usd": "5.00", "duration_minutes": 60}
PUBLIC = {
    ("post", "/api/auth/signup"), ("post", "/api/auth/login"), ("post", "/api/auth/logout"),
    ("get", "/api/auth/csrf"), ("get", "/api/health"), ("get", "/api/meta"),
}


def routes() -> list[tuple[str, str]]:
    return [(m, p) for p, ops in create_app().openapi()["paths"].items() for m in ops]


async def login(c, email="aman@example.com", password="wrong-password"):
    return await c.post("/api/auth/login", json={"email": email, "password": password})


# ---- rate limits -----------------------------------------------------------------------


async def test_password_guessing_is_stopped(client, make_client):
    await signup(client)
    c = await make_client()
    codes = [(await login(c)).status_code for _ in range(ratelimit.LOGIN_PAIR.count)]
    assert set(codes) == {401}
    blocked = await login(c, password=PASSWORD)  # even the right password has to wait now
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0 and "Try again in" in blocked.json()["detail"]
    assert (await login(c, email="other@example.com")).status_code == 401  # other accounts still work


async def test_parallel_guesses_cannot_slip_past(client, make_client):
    await signup(client)
    c = await make_client()
    codes = [r.status_code for r in await asyncio.gather(*(login(c) for _ in range(20)))]
    # A window boundary mid-test could allow one more batch, so compare against a full count.
    assert codes.count(401) == ratelimit.LOGIN_PAIR.count and codes.count(429) == 10


async def test_signing_in_resets_the_count(client, make_client):
    await signup(client)
    c = await make_client()
    for _ in range(3):
        for _ in range(ratelimit.LOGIN_PAIR.count - 1):
            assert (await login(c)).status_code == 401
        assert (await login(c, password=PASSWORD)).status_code == 200


async def test_trying_many_accounts_from_one_address_is_stopped(client):
    codes = [(await login(client, email=f"u{i}@example.com")).status_code
             for i in range(ratelimit.LOGIN_IP.count + 1)]
    assert codes[-1] == 429 and 429 not in codes[:-1]


async def test_adding_keys_is_limited_per_user(client, make_client):
    await signup(client)
    bad = {"provider": "openai", "label": "k", "api_key": "nope"}
    codes = [(await client.post("/api/keys", json=bad)).status_code for _ in range(ratelimit.ADD_KEY.count + 1)]
    assert codes[-1] == 429 and set(codes[:-1]) == {422}
    other = await make_client()
    await signup(other, email="b@example.com")
    assert (await other.post("/api/keys", json=bad)).status_code == 422


async def test_counters_hold_no_emails_or_addresses(client):
    await login(client, email="private@example.com")
    async with new_session() as db:
        rows = str((await db.execute(text("SELECT * FROM attempt_counters"))).all())
    assert "private" not in rows and "127.0.0.1" not in rows


# ---- every route -----------------------------------------------------------------------


async def test_every_route_needs_sign_in(client):
    checked = 0
    for method, path in routes():
        if (method, path) in PUBLIC:
            continue
        for name in ("grant_id", "key_id", "req_id", "token", "handle"):
            path = path.replace("{%s}" % name, str(uuid.uuid4()))
        assert "{" not in path, f"unknown path parameter in {path}"
        r = await client.request(method, path, **({} if method in ("get", "delete") else {"json": {}}))
        assert r.status_code == 401, (method, path, r.status_code)
        checked += 1
    assert checked >= 20


async def test_strangers_get_404_for_everyone_elses_things(client, make_client):
    """Acceptance test 9, on every route that takes an id."""
    owner = await signup(client)
    guest, stranger = await make_client(), await make_client()
    await signup(guest, email="g@example.com", name="Guest")
    await signup(stranger, email="s@example.com", name="Stranger")
    key_id = await add_key_direct(owner["id"])
    inv = (await client.post("/api/grants", json={**TERMS, "label": "x", "provider_key_ids": [key_id]})).json()
    assert (await guest.post(f"/api/invites/{inv['invite_token']}/claim")).status_code == 200
    req = (await guest.post("/api/requests", json={"owner_handle": owner["handle"], "note": "hi"})).json()
    ids = {"grant_id": inv["grant"]["id"], "key_id": key_id, "req_id": req["id"]}
    bodies = {"approve": {**TERMS, "provider_key_ids": [key_id]}, "extend": {"add_minutes": 60},
              "topup": {"amount_usd": "1.00"}}
    checked = 0
    for method, path in routes():
        name = next((n for n in ids if "{%s}" % n in path), None)
        if name is None:
            continue
        url = path.replace("{%s}" % name, ids[name])
        extra = {} if method in ("get", "delete") else {"json": bodies.get(path.rsplit("/", 1)[-1], {})}
        r = await stranger.request(method, url, **extra)
        assert r.status_code == 404, (method, path, r.status_code, r.text)
        checked += 1
    assert checked >= 12
    for path in ("/api/keys", "/api/grants/owned", "/api/grants/received", "/api/requests/incoming",
                 "/api/requests/outgoing"):
        assert (await stranger.get(path)).json() == []
    # The stranger's calls changed nothing.
    assert (await guest.get(f"/api/grants/{ids['grant_id']}")).json()["status"] == "active"
    # A stranger can't lend out someone else's key either.
    r = await stranger.post("/api/grants", json={**TERMS, "label": "x", "provider_key_ids": [key_id]})
    assert r.status_code in (404, 422)


async def test_odd_requests_are_refused_cleanly(client):
    big = await client.post("/api/auth/login", content=b"x" * 70_000, headers={"content-type": "application/json"})
    assert big.status_code == 413
    weird = await client.post("/api/auth/logout", headers={"x-csrf-token": "é".encode("latin-1")}, auth=None)
    assert weird.status_code == 403


# ---- gateway ---------------------------------------------------------------------------


async def test_gateway_refuses_strangers_before_reading_the_body(gw):

    async def body():
        for _ in range(100):
            yield b"x" * 1000

    r = await gw.post("/v1/messages", content=body(), headers={"x-api-key": "sk-share-nope"})
    assert r.status_code == 401
    r = await gw.post("/v1/messages", content=b"not json", headers={"x-api-key": "sk-share-nope"})
    assert r.status_code == 401  # not 400: the body was never looked at


async def test_gateway_caps_bodies_that_do_not_declare_a_size(gw, monkeypatch):
    from sharebox.config import get_settings

    monkeypatch.setattr(get_settings(), "gateway_max_body_bytes", 5000)
    g = await make_grant()

    async def body():
        for _ in range(100):
            yield b"x" * 1000

    r = await gw.post("/v1/messages", content=body(), headers={"x-api-key": g["key"]})
    assert r.status_code == 413


async def test_secrets_and_content_stay_out_of_logs_and_answers(gw, caplog):
    """Acceptance test 7, across success, streaming and provider errors that echo the key."""
    from sharebox.devtools.mock_provider import MOCK

    caplog.set_level(logging.DEBUG)
    g = await make_grant(providers=("anthropic", "openai"))
    seen = ""
    for extra in ({}, {"stream": True}):
        for path, model in (("/v1/messages", "claude-sonnet-4-5"), ("/v1/chat/completions", "gpt-4.1")):
            r = await gw.post(path, headers={"Authorization": f"Bearer {g['key']}"}, json={
                "model": model, "max_tokens": 600, "messages": [{"role": "user", "content": "PRIVATE-PROMPT"}], **extra})
            assert r.status_code == 200
            seen += r.text + str(r.headers)
    MOCK["status"], MOCK["error_body"] = 400, {"error": {"message": f"bad key {OWNER_SECRETS['anthropic']}"}}
    r = await gw.post("/v1/messages", headers={"x-api-key": g["key"]}, json={
        "model": "claude-sonnet-4-5", "max_tokens": 600, "messages": [{"role": "user", "content": "PRIVATE-PROMPT"}]})
    seen += r.text
    await settled(gw.gateway_app)
    for secret in (*OWNER_SECRETS.values(), "PRIVATE-PROMPT", g["key"]):
        assert secret not in caplog.text
    for secret in OWNER_SECRETS.values():
        assert secret not in seen


async def test_database_errors_do_not_print_values(engine):
    with pytest.raises(Exception) as err:
        async with new_session() as db:
            await db.execute(text("SELECT CAST(:v AS integer) / 0, no_such_column"), {"v": 424242})
    assert "424242" not in str(err.value)


# ---- production settings -----------------------------------------------------------------

GOOD = dict(environment="production", cookie_secure=True, gateway_public_url="https://gw.example.com",
            database_url="postgresql+asyncpg://sharebox:long-random@db/sharebox",
            openai_base_url="https://api.openai.com", anthropic_base_url="https://api.anthropic.com",
            google_base_url="https://generativelanguage.googleapis.com")


def test_safe_production_settings_pass():
    check_production(Settings(_env_file=None, **GOOD))
    check_production(Settings(_env_file=None))  # development defaults aren't checked


@pytest.mark.parametrize("change, named", [
    ({"cookie_secure": False}, "COOKIE_SECURE"),
    ({"gateway_public_url": "http://gw.example.com"}, "GATEWAY_PUBLIC_URL"),
    ({"openai_base_url": "http://localhost:8009"}, "OPENAI_BASE_URL"),
    ({"database_url": "postgresql+asyncpg://sharebox:sharebox@db/sharebox"}, "DATABASE_URL"),
])
def test_unsafe_production_settings_stop_startup(change, named):
    with pytest.raises(UnsafeConfig, match=named):
        check_production(Settings(_env_file=None, **{**GOOD, **change}))
