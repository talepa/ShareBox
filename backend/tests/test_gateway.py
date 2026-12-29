"""Gateway (Milestone 3): auth, grant checks, reserve -> settle, usage records, error formats.

Upstream calls go to the in-process mock provider (sharebox.devtools.mock_provider).
"""

import asyncio
import json
import time

import httpx
import pytest

from conftest import OWNER_SECRETS, PRICES, grant_row, make_grant, run_sql, signup, usage_rows
from sharebox.devtools import mock_provider
from sharebox.devtools.mock_provider import CALLS, MOCK

SONNET = "claude-sonnet-4-5"


def msg(model=SONNET, text="Hello", **extra):
    return {"model": model, "max_tokens": 1000, "messages": [{"role": "user", "content": text}], **extra}


def chat(model="gpt-4.1", text="Hello", **extra):
    return {"model": model, "messages": [{"role": "user", "content": text}], **extra}


def anth(key):
    return {"x-api-key": key, "anthropic-version": "2023-06-01"}


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


# ---------- auth ----------

async def test_missing_and_unknown_keys_are_401_in_each_format(gw):
    r = await gw.post("/v1/messages", json=msg(), headers={"anthropic-version": "2023-06-01"})
    assert r.status_code == 401
    assert r.json()["type"] == "error" and r.json()["error"]["type"] == "authentication_error"

    r = await gw.post("/v1/chat/completions", json=chat(), headers=bearer("sk-share-nope"))
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_api_key"

    r = await gw.post("/v1/chat/completions", json=chat(), headers=bearer(OWNER_SECRETS["openai"]))
    assert r.status_code == 401  # a provider key is not a ShareBox key


async def test_both_header_styles_work(gw):
    g = await make_grant()
    r1 = await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))
    r2 = await gw.post("/v1/messages", json=msg(), headers={**bearer(g["key"]), "anthropic-version": "2023-06-01"})
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text
    assert r1.json()["content"][0]["text"] == "Mock reply"


async def test_revoked_guest_key_is_401(gw):
    g = await make_grant()
    await run_sql("UPDATE guest_keys SET revoked_at = now() WHERE grant_id = :g", g=g["grant_id"])
    r = await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))
    assert r.status_code == 401


# ---------- the owner's key goes upstream, the guest key never does ----------

async def test_owner_key_forwarded_guest_key_not(gw):
    g = await make_grant(providers=("anthropic", "openai"))
    await gw.post("/v1/messages", json=msg(), headers={**anth(g["key"]), "anthropic-beta": "some-beta"})
    await gw.post("/v1/chat/completions", json=chat(), headers=bearer(g["key"]))
    a, o = CALLS
    assert a["path"] == "/v1/messages"
    assert a["headers"]["x-api-key"] == OWNER_SECRETS["anthropic"]
    assert a["headers"]["anthropic-beta"] == "some-beta"
    assert o["path"] == "/v1/chat/completions"
    assert o["headers"]["authorization"] == f"Bearer {OWNER_SECRETS['openai']}"
    for call in CALLS:
        assert g["key"] not in json.dumps(call["headers"])
        assert g["key"] not in json.dumps(call["body"])


# ---------- grant state ----------

@pytest.mark.parametrize(
    ("sql", "code"),
    [
        ("UPDATE grants SET status = 'paused' WHERE id = :g", "grant_paused"),
        ("UPDATE grants SET status = 'revoked', revoked_at = now() WHERE id = :g", "grant_revoked"),
        ("UPDATE grants SET ends_at = now() - interval '1 second' WHERE id = :g", "grant_expired"),
        ("UPDATE grants SET spent_micro = budget_micro WHERE id = :g", "grant_exhausted"),
    ],
)
async def test_inactive_grants_are_403(gw, sql, code):
    g = await make_grant()
    await run_sql(sql, g=g["grant_id"])
    r = await gw.post("/v1/chat/completions", json=chat(SONNET), headers=bearer(g["key"]))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == code
    assert CALLS == []  # never reached the provider


async def test_expired_grant_fails_even_with_budget_left(gw):
    g = await make_grant(budget_usd=100, ends_in_seconds=1)
    assert (await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))).status_code == 200
    await asyncio.sleep(1.2)
    r = await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))
    assert r.status_code == 403
    assert "time is up" in r.json()["error"]["message"]


async def test_revoke_through_app_api_blocks_the_next_request_within_a_second(gw, client):
    owner = await signup(client)
    g = await make_grant(owner_id=owner["id"])
    assert (await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))).status_code == 200
    assert (await client.post(f"/api/grants/{g['grant_id']}/revoke")).status_code == 200
    started = time.monotonic()
    r = await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))
    assert r.status_code in (401, 403)  # the revoke also revokes the guest key
    assert time.monotonic() - started < 1


# ---------- models and providers ----------

async def test_disallowed_model_is_403_and_absent_from_models(gw):
    g = await make_grant(providers=("anthropic", "openai"), allowed_models=["claude-haiku-4-5", "gpt-5*"])
    r = await gw.post("/v1/messages", json=msg(SONNET), headers=anth(g["key"]))
    assert r.status_code == 403
    assert r.json()["error"]["type"] == "permission_error"
    assert "claude-haiku-4-5" in r.json()["error"]["message"]

    ok = await gw.post("/v1/messages", json=msg("claude-haiku-4-5-20251001"), headers=anth(g["key"]))
    assert ok.status_code == 200, ok.text  # a dated version of an allowed model is allowed

    models = await gw.get("/v1/models", headers=bearer(g["key"]))
    ids = [m["id"] for m in models.json()["data"]]
    assert SONNET not in ids
    assert "claude-haiku-4-5" in ids
    assert {"gpt-5", "gpt-5-mini", "gpt-5-nano", "gpt-5-codex"} <= set(ids)
    assert "gpt-4.1" not in ids


async def test_models_lists_priced_models_of_linked_providers_only(gw):
    g = await make_grant(providers=("google",))
    body = (await gw.get("/v1/models", headers=anth(g["key"]))).json()
    ids = [m["id"] for m in body["data"]]
    assert ids and all(i.startswith("gemini") for i in ids)
    assert body["has_more"] is False and body["first_id"] == ids[0]  # Anthropic-style fields too


async def test_provider_not_on_grant_is_403(gw):
    g = await make_grant(providers=("anthropic",))
    r = await gw.post("/v1/chat/completions", json=chat("gpt-4.1"), headers=bearer(g["key"]))
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "provider_not_allowed"


async def test_deleted_owner_key_is_403(gw):
    g = await make_grant()
    await run_sql("UPDATE provider_keys SET status = 'deleted', encrypted_key = NULL")
    r = await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))
    assert r.status_code == 403
    assert r.json()["error"]["message"] == "The owner removed the Anthropic key for this grant."


async def test_unpriced_model_is_refused(gw):
    g = await make_grant(providers=("openai",))
    r = await gw.post("/v1/chat/completions", json=chat("gpt-99-turbo"), headers=bearer(g["key"]))
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "model_not_priced"


async def test_chat_routes_by_model_to_each_provider(gw):
    g = await make_grant(providers=("anthropic", "openai", "google"))
    for model in ("gpt-4.1", SONNET, "gemini-2.5-flash"):
        r = await gw.post("/v1/chat/completions", json=chat(model), headers=bearer(g["key"]))
        assert r.status_code == 200, r.text
    assert [c["path"] for c in CALLS] == [
        "/v1/chat/completions", "/v1/chat/completions", "/v1beta/openai/chat/completions",
    ]
    assert CALLS[2]["headers"]["authorization"] == f"Bearer {OWNER_SECRETS['google']}"
    assert {u["provider"] for u in await usage_rows(g["grant_id"])} == {"openai", "anthropic", "google"}


async def test_responses_endpoint(gw):
    g = await make_grant(providers=("openai",))
    r = await gw.post("/v1/responses", json={"model": "gpt-5", "input": "Hi"}, headers=bearer(g["key"]))
    assert r.status_code == 200, r.text
    assert CALLS[0]["path"] == "/v1/responses"
    assert CALLS[0]["body"]["max_output_tokens"] == 4096  # cap added so the worst case is bounded
    (u,) = await usage_rows(g["grant_id"])
    assert u["endpoint"] == "responses" and u["output_tokens"] == 40


async def test_count_tokens_is_free_but_checked(gw):
    g = await make_grant()
    r = await gw.post("/v1/messages/count_tokens", json={"model": SONNET, "messages": [{"role": "user", "content": "hi"}]},
                      headers=anth(g["key"]))
    assert r.status_code == 200 and r.json()["input_tokens"] > 0
    assert (await grant_row(g["grant_id"]))["spent_micro"] == 0
    await run_sql("UPDATE grants SET status = 'paused' WHERE id = :g", g=g["grant_id"])
    r = await gw.post("/v1/messages/count_tokens", json={"model": SONNET, "messages": []}, headers=anth(g["key"]))
    assert r.status_code == 403


# ---------- reserve -> settle ----------

async def test_real_cost_is_charged_and_reservation_released(gw):
    g = await make_grant()
    MOCK["cache_read"], MOCK["cache_write"] = 1000, 200
    r = await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))
    assert r.status_code == 200
    (u,) = await usage_rows(g["grant_id"])
    uncached = u["input_tokens"] - 1200
    # Sonnet 4.5: $3/M in, $15/M out, $0.30/M cache read, $3.75/M cache write.
    expected = -(-(uncached * 3_000_000 + 1000 * 300_000 + 200 * 3_750_000 + 40 * 15_000_000) // 1_000_000)
    assert u["cost_micro"] == expected
    assert u["status"] == "ok" and u["http_status"] == 200
    assert u["cache_read_tokens"] == 1000 and u["cache_write_tokens"] == 200 and u["output_tokens"] == 40
    assert u["estimate_micro"] >= u["cost_micro"]
    row = await grant_row(g["grant_id"])
    assert row["spent_micro"] == expected and row["reserved_micro"] == 0


async def test_no_usage_in_response_charges_the_estimate(gw):
    g = await make_grant()
    MOCK["no_usage"] = True
    assert (await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))).status_code == 200
    (u,) = await usage_rows(g["grant_id"])
    assert u["cost_micro"] == u["estimate_micro"] > 0
    assert (await grant_row(g["grant_id"]))["reserved_micro"] == 0


async def test_twenty_parallel_requests_never_exceed_one_dollar(gw):
    """Acceptance test 1. Each request may cost up to ~$0.06 and uses all of it."""
    g = await make_grant(budget_usd=1)
    MOCK["fill_output"] = True
    MOCK["delay"] = 0.05
    body = msg(max_tokens=4000)
    results = await asyncio.gather(*[gw.post("/v1/messages", json=body, headers=anth(g["key"])) for _ in range(20)])
    codes = [r.status_code for r in results]
    row = await grant_row(g["grant_id"])
    rows = await usage_rows(g["grant_id"])
    assert row["spent_micro"] <= row["budget_micro"] == 1_000_000
    assert row["reserved_micro"] == 0
    assert sum(u["cost_micro"] for u in rows) == row["spent_micro"]
    assert codes.count(200) >= 15
    assert set(codes) <= {200, 403}
    for r in results:
        if r.status_code == 403:
            assert r.json()["error"]["type"] == "permission_error"


async def test_output_cap_is_lowered_to_fit_the_remaining_budget(gw):
    g = await make_grant(budget_usd=0.03)  # 0.03 / $15 per M = 2000 output tokens at most
    r = await gw.post("/v1/messages", json=msg(max_tokens=32000), headers=anth(g["key"]))
    assert r.status_code == 200, r.text
    sent = CALLS[0]["body"]["max_tokens"]
    assert 512 <= sent < 2000
    assert r.headers["x-sharebox-output-cap"] == str(sent)


async def test_request_too_big_for_the_budget_is_refused_before_the_provider(gw):
    g = await make_grant(budget_usd=0.01)
    r = await gw.post("/v1/messages", json=msg(text="x" * 20000), headers=anth(g["key"]))
    assert r.status_code == 403
    assert r.json()["error"]["type"] == "permission_error"
    assert "Not enough budget" in r.json()["error"]["message"]
    assert CALLS == []
    assert await grant_row(g["grant_id"]) == {"budget_micro": 10_000, "spent_micro": 0, "reserved_micro": 0}


async def test_missing_output_cap_is_added_for_openai(gw):
    g = await make_grant(providers=("openai",))
    await gw.post("/v1/chat/completions", json=chat(), headers=bearer(g["key"]))
    assert CALLS[0]["body"]["max_completion_tokens"] == 4096


async def test_rate_limit_is_429_with_retry_after(gw):
    g = await make_grant(rate=2)
    for _ in range(2):
        assert (await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))).status_code == 200
    r = await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))
    assert r.status_code == 429
    assert r.json()["error"]["type"] == "rate_limit_error"
    assert 1 <= int(r.headers["retry-after"]) <= 60


# ---------- provider errors ----------

async def test_rejected_owner_key_is_502_and_never_echoed(gw):
    g = await make_grant(providers=("openai",))
    bad = "sk-proj-" + "b" * 37 + "BAD"
    await run_sql("UPDATE provider_keys SET last4 = 'xBAD'")
    from sharebox.core import vault
    from sharebox.db import new_session
    from sqlalchemy import text

    async with new_session() as db:
        (kid,) = (await db.execute(text("SELECT id FROM provider_keys"))).one()
        await db.execute(text("UPDATE provider_keys SET encrypted_key = :e"), {"e": vault.encrypt(bad, kid)})
        await db.commit()
    r = await gw.post("/v1/chat/completions", json=chat(), headers=bearer(g["key"]))
    assert r.status_code == 502
    assert r.json()["error"]["code"] == "provider_auth_failed"
    assert bad not in r.text and bad[:8] not in r.text and "BAD" not in r.text
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "provider_error" and u["cost_micro"] == 0
    assert (await grant_row(g["grant_id"]))["reserved_micro"] == 0


async def test_provider_error_passes_status_with_keys_scrubbed(gw):
    g = await make_grant(providers=("openai",))
    MOCK["status"] = 400
    MOCK["error_body"] = {"error": {"message": f"Bad request for key {OWNER_SECRETS['openai']} (sk-proj-abc123)"}}
    r = await gw.post("/v1/chat/completions", json=chat(), headers=bearer(g["key"]))
    assert r.status_code == 400
    assert OWNER_SECRETS["openai"] not in r.text and "sk-proj" not in r.text
    assert "[redacted]" in r.json()["error"]["message"]
    assert (await grant_row(g["grant_id"]))["spent_micro"] == 0


async def test_provider_429_keeps_retry_after(gw):
    g = await make_grant()
    MOCK["status"] = 429
    MOCK["error_body"] = {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}}
    r = await gw.post("/v1/messages", json=msg(), headers=anth(g["key"]))
    assert r.status_code == 429
    assert r.json()["error"]["message"] == "Anthropic: slow down"


class FailingTransport(httpx.AsyncBaseTransport):
    def __init__(self, exc):
        self.exc = exc

    async def handle_async_request(self, request):
        raise self.exc("boom", request=request)


@pytest.mark.parametrize(("exc", "status", "charged"), [(httpx.ConnectError, 502, False), (httpx.ReadTimeout, 504, True)])
async def test_upstream_failures(engine, exc, status, charged):
    """Never reached the provider: nothing charged. Timed out after sending: the estimate is charged."""
    import json as _json

    from sharebox import pricing
    from sharebox.db import new_session
    from sharebox.gateway.main import create_app

    async with new_session() as db:
        await pricing.upsert(db, pricing.parse_seed(_json.loads(PRICES.read_text(encoding="utf-8"))))
    app = create_app(upstream_transport=FailingTransport(exc))
    g = await make_grant()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://gw") as c:
        r = await c.post("/v1/messages", json=msg(), headers=anth(g["key"]))
    assert r.status_code == status
    (u,) = await usage_rows(g["grant_id"])
    row = await grant_row(g["grant_id"])
    assert row["reserved_micro"] == 0
    assert row["spent_micro"] == (u["estimate_micro"] if charged else 0)


# ---------- stale reservations ----------

async def test_cleanup_charges_and_releases_stale_reservations(gw):
    from sharebox.db import new_session
    from sharebox.gateway import budget

    g = await make_grant()
    async with new_session() as db:
        rid = await budget.reserve(db, __import__("uuid").UUID(g["grant_id"]), 5000, provider="anthropic",
                                   model=SONNET, endpoint="messages", ttl_seconds=-1)
    assert rid is not None
    assert (await grant_row(g["grant_id"]))["reserved_micro"] == 5000
    async with new_session() as db:
        assert await budget.cleanup(db) == 1
    row = await grant_row(g["grant_id"])
    assert row["reserved_micro"] == 0 and row["spent_micro"] == 5000
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "stale" and u["cost_micro"] == 5000


# ---------- privacy ----------

async def test_no_prompt_or_answer_and_no_keys_are_stored(gw):
    """Acceptance tests 7 and 10: nothing from the conversation, and no key, lands in the database."""
    from sharebox.db import new_session
    from sqlalchemy import text

    g = await make_grant(providers=("anthropic", "openai"))
    marker = "PURPLE-ELEPHANT-7731"
    await gw.post("/v1/messages", json=msg(text=marker), headers=anth(g["key"]))
    await gw.post("/v1/chat/completions", json=chat(text=marker), headers=bearer(g["key"]))
    async with new_session() as db:
        tables = [r[0] for r in await db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))]
        for t in tables:
            dump = " ".join(r[0] for r in await db.execute(text(f'SELECT row_to_json(x)::text FROM "{t}" x')))
            assert marker not in dump, t
            assert "Mock reply" not in dump, t
            assert g["key"] not in dump, t
            for secret in OWNER_SECRETS.values():
                assert secret not in dump, t


async def test_not_found_route(gw):
    r = await gw.get("/v1/embeddings")
    assert r.status_code == 404


def test_mock_reset_is_clean():
    mock_provider.reset()
    assert MOCK["status"] == 200 and CALLS == []


@pytest.mark.parametrize("stream", [False, True])
async def test_hour_long_cache_writes_are_reserved_and_charged_at_their_own_price(gw, stream):
    g = await make_grant()
    await run_sql("UPDATE model_prices SET cache_write_long_per_m = 6000000 WHERE model = 'claude-sonnet-4-5'")
    MOCK["cache_write"], MOCK["cache_write_1h"] = 1000, 1000
    body = {"model": "claude-sonnet-4-5", "max_tokens": 600, "stream": stream, "messages": [{"role": "user", "content": [
        {"type": "text", "text": "x" * 10_000, "cache_control": {"type": "ephemeral", "ttl": "1h"}}]}]}
    assert (await gw.post("/v1/messages", json=body, headers=anth(g["key"]))).status_code == 200
    (u,) = await usage_rows(g["grant_id"])
    uncached = u["input_tokens"] - 1000
    assert u["cost_micro"] == uncached * 3 + 1000 * 6 + 40 * 15
    assert u["estimate_micro"] >= 4000 * 6 + 600 * 15  # held at the 1h price from the start


async def test_unreported_cache_writes_are_charged_at_the_dearer_rate(gw):
    g = await make_grant(providers=("openai",))
    await run_sql("UPDATE model_prices SET cache_write_per_m = 2500000 WHERE model = 'gpt-4.1'")
    r = await gw.post("/v1/chat/completions", headers={"Authorization": f"Bearer {g['key']}"},
                      json={"model": "gpt-4.1", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200
    (u,) = await usage_rows(g["grant_id"])
    assert u["cost_micro"] == -(-(u["input_tokens"] * 2_500_000 + u["output_tokens"] * 8_000_000) // 1_000_000)


@pytest.mark.parametrize("path, extra", [
    ("/v1/responses", {"input": "hi", "previous_response_id": "resp_1"}),
    ("/v1/responses", {"input": [{"role": "user", "content": [{"type": "input_file", "file_id": "file-1"}]}]}),
    ("/v1/responses", {"input": [{"role": "user", "content": [{"type": "input_file", "file_url": "https://x.test/a.pdf"}]}]}),
    ("/v1/chat/completions", {"messages": [{"role": "user", "content": [{"type": "file", "file": {"file_id": "file-1"}}]}]}),
])
async def test_content_that_cannot_be_measured_is_refused(gw, path, extra):
    g = await make_grant(providers=("openai",))
    r = await gw.post(path, json={"model": "gpt-4.1", **extra}, headers={"Authorization": f"Bearer {g['key']}"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "content_not_measurable"
    assert CALLS == [] and (await grant_row(g["grant_id"]))["reserved_micro"] == 0


async def test_extra_cost_options_and_hosted_tools_are_dropped(gw):
    g = await make_grant(providers=("openai",))
    fn = {"type": "function", "name": "f", "parameters": {"type": "object"}}
    r = await gw.post("/v1/responses", headers={"Authorization": f"Bearer {g['key']}"}, json={
        "model": "gpt-4.1", "input": "hi", "service_tier": "priority", "tools": [{"type": "web_search"}, fn]})
    assert r.status_code == 200 and r.headers["x-sharebox-removed-tools"] == "1"
    sent = CALLS[0]["body"]
    assert "service_tier" not in sent and sent["tools"] == [fn]


async def test_two_output_limits_become_one(gw):
    g = await make_grant(providers=("openai",))
    r = await gw.post("/v1/chat/completions", headers={"Authorization": f"Bearer {g['key']}"}, json={
        "model": "gpt-4.1", "max_tokens": 600, "max_completion_tokens": 100_000, "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200
    assert CALLS[0]["body"]["max_tokens"] == CALLS[0]["body"]["max_completion_tokens"] == 600
