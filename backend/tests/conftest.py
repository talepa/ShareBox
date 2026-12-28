import base64
import os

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


async def signup(client: httpx.AsyncClient, email: str = "aman@example.com", name: str = "Aman"):
    r = await client.post(
        "/api/auth/signup", json={"email": email, "name": name, "password": "correct horse battery"}
    )
    assert r.status_code == 201, r.text
    return r.json()
