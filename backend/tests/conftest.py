import base64
import os
from pathlib import Path

# Test-only settings, set before anything reads them.
os.environ["VAULT_MASTER_KEY"] = base64.b64encode(b"t" * 32).decode()
os.environ["COOKIE_SECURE"] = "false"

import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from sharebox.config import get_settings  # noqa: E402

get_settings.cache_clear()

import sharebox.models  # noqa: E402,F401
from sharebox.api.main import create_app  # noqa: E402
from sharebox.core.security import CSRF_COOKIE, CSRF_HEADER  # noqa: E402
from sharebox.db import Base, init_engine  # noqa: E402

# A fixed price list, so tests don't change when real prices do.
PRICES = Path(__file__).parent / "data" / "prices.json"
TABLES = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))


@pytest.fixture(scope="session")
async def engine():
    eng = init_engine(get_settings().test_database_url)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest.fixture(autouse=True)
async def clean_db(engine):
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    yield


class CsrfFromCookie(httpx.Auth):
    """Echo the CSRF cookie in the header on every request, like the frontend does."""

    def __init__(self, client_ref: list):
        self.client_ref = client_ref

    def auth_flow(self, request):
        token = self.client_ref[0].cookies.get(CSRF_COOKIE)
        if token:
            request.headers[CSRF_HEADER] = token
        yield request


async def _make_client() -> httpx.AsyncClient:
    ref: list = []
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()),
        base_url="http://test",
        auth=CsrfFromCookie(ref),
    )
    ref.append(client)
    await client.get("/api/auth/csrf")
    return client


@pytest.fixture
async def client():
    c = await _make_client()
    yield c
    await c.aclose()


@pytest.fixture
async def make_client():
    """Factory for extra independent clients (e.g. a second user)."""
    made: list[httpx.AsyncClient] = []

    async def factory() -> httpx.AsyncClient:
        c = await _make_client()
        made.append(c)
        return c

    yield factory
    for c in made:
        await c.aclose()


async def add_key_direct(owner_id: str, provider: str = "anthropic", label: str = "Key") -> str:
    """Insert an (encrypted) provider key without calling the provider. Returns its id."""
    import uuid as _uuid

    from sharebox.core import vault
    from sharebox.db import get_session
    from sharebox.models import ProviderKey

    kid = _uuid.uuid4()
    secret = {"anthropic": "sk-ant-api03-", "openai": "sk-proj-", "google": "AIza"}[provider] + "k" * 40
    async for db in get_session():
        db.add(ProviderKey(id=kid, owner_id=_uuid.UUID(owner_id), provider=provider, label=label,
                           encrypted_key=vault.encrypt(secret, kid), last4=secret[-4:], status="active"))
        await db.commit()
    return str(kid)


async def run_sql(sql: str, **params) -> None:
    from sharebox.db import get_session

    async for db in get_session():
        await db.execute(text(sql), params)
        await db.commit()


@pytest.fixture
async def gw(engine):
    """A gateway client whose upstream calls go to the in-process mock provider."""
    import json

    from sharebox import pricing
    from sharebox.db import new_session
    from sharebox.devtools import mock_provider
    from sharebox.devtools.asgi_stream import StreamingASGITransport
    from sharebox.gateway.main import create_app as create_gateway

    mock_provider.reset()
    async with new_session() as db:
        await pricing.upsert(db, pricing.parse_seed(json.loads(PRICES.read_text(encoding="utf-8"))))
    app = create_gateway(upstream_transport=StreamingASGITransport(mock_provider.app))
    # Streams arrive piece by piece, and closing one early is a client hanging up.
    async with httpx.AsyncClient(transport=StreamingASGITransport(app), base_url="http://gw", timeout=30) as c:
        c.gateway_app = app  # type: ignore[attr-defined]
        yield c
    await settled(app)
    await app.state.http.aclose()


async def settled(app) -> None:
    """Wait for stream readers still settling after their client left."""
    import asyncio

    for _ in range(200):
        if not app.state.tasks:
            return
        await asyncio.gather(*list(app.state.tasks), return_exceptions=True)
    raise AssertionError("stream readers never finished")


OWNER_SECRETS = {"anthropic": "sk-ant-api03-" + "o" * 40, "openai": "sk-proj-" + "o" * 40, "google": "AIza" + "o" * 40}


async def make_grant(
    *,
    owner_id: str | None = None,
    budget_usd: float = 5,
    providers: tuple[str, ...] = ("anthropic",),
    allowed_models: list[str] | None = None,
    rate: int = 1000,
    status: str = "active",
    ends_in_seconds: int = 3600,
) -> dict:
    """Insert owner (unless given), guest, owner keys, an active grant and a guest key, directly.

    Returns {"key": guest key, "grant_id": ..., "owner_id": ..., "secrets": owner keys}.
    """
    import uuid as _uuid
    from datetime import UTC, datetime, timedelta

    from sharebox.core import vault
    from sharebox.core.guest_keys import new_guest_key
    from sharebox.db import new_session
    from sharebox.models import Grant, GrantProviderKey, GuestKey, ProviderKey, User

    async with new_session() as db:
        if owner_id is None:
            owner = User(email=f"o-{_uuid.uuid4().hex[:8]}@example.com", handle=f"o-{_uuid.uuid4().hex[:8]}",
                         name="Owner", password_hash="x")
            db.add(owner)
            await db.flush()
            oid = owner.id
        else:
            oid = _uuid.UUID(owner_id)
        guest = User(email=f"g-{_uuid.uuid4().hex[:8]}@example.com", handle=f"g-{_uuid.uuid4().hex[:8]}",
                     name="Guest", password_hash="x")
        db.add(guest)
        await db.flush()
        now = datetime.now(UTC)
        g = Grant(owner_id=oid, guest_id=guest.id, budget_micro=int(budget_usd * 1_000_000), spent_micro=0,
                  reserved_micro=0, starts_at=now - timedelta(seconds=5), ends_at=now + timedelta(seconds=ends_in_seconds),
                  allowed_models=allowed_models or [], rate_limit_per_min=rate, status=status)
        db.add(g)
        await db.flush()
        for p in providers:
            kid = _uuid.uuid4()
            db.add(ProviderKey(id=kid, owner_id=oid, provider=p, label=p, encrypted_key=vault.encrypt(OWNER_SECRETS[p], kid),
                               last4=OWNER_SECRETS[p][-4:], status="active"))
            await db.flush()
            db.add(GrantProviderKey(grant_id=g.id, provider=p, provider_key_id=kid))
        key, key_hash, prefix = new_guest_key()
        db.add(GuestKey(grant_id=g.id, key_hash=key_hash, prefix=prefix))
        await db.commit()
        return {"key": key, "grant_id": str(g.id), "owner_id": str(oid), "secrets": OWNER_SECRETS}


async def grant_row(grant_id: str) -> dict:
    from sharebox.db import new_session

    async with new_session() as db:
        row = (await db.execute(text("SELECT budget_micro, spent_micro, reserved_micro FROM grants WHERE id = :g"),
                                {"g": grant_id})).mappings().one()
        return dict(row)


async def usage_rows(grant_id: str) -> list[dict]:
    from sharebox.db import new_session

    async with new_session() as db:
        rows = await db.execute(text("SELECT * FROM usage_records WHERE grant_id = :g ORDER BY created_at"), {"g": grant_id})
        return [dict(r) for r in rows.mappings()]


async def signup(client: httpx.AsyncClient, email: str = "aman@example.com", name: str = "Aman"):
    r = await client.post(
        "/api/auth/signup", json={"email": email, "name": name, "password": "correct horse battery"}
    )
    assert r.status_code == 201, r.text
    return r.json()
