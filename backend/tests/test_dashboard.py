"""Milestone 5 backend: per-grant usage, alerts, meta."""

from conftest import make_grant, run_sql, signup

SONNET = "claude-sonnet-4-5"


def anth(key):
    return {"x-api-key": key, "anthropic-version": "2023-06-01"}


async def _use(gw, key, n=1, model=SONNET):
    for _ in range(n):
        r = await gw.post("/v1/messages", headers=anth(key), json={
            "model": model, "max_tokens": 100, "messages": [{"role": "user", "content": "secret prompt"}]})
        assert r.status_code == 200, r.text


async def test_meta(client):
    r = await client.get("/api/meta")
    assert r.json() == {"gateway_url": "http://localhost:8001", "openai_base_url": "http://localhost:8001/v1"}


async def test_usage_for_owner_and_guest_only(gw, client, make_client):
    owner = await signup(client)
    g = await make_grant(owner_id=owner["id"], providers=("anthropic",))
    await _use(gw, g["key"], 2)
    await _use(gw, g["key"], 1, model="claude-haiku-4-5")

    r = await client.get(f"/api/grants/{g['grant_id']}/usage")
    assert r.status_code == 200
    u = r.json()
    assert u["requests"] == 3 and u["output_tokens"] == 120 and u["cost_micro"] > 0
    assert [m["model"] for m in u["by_model"]] == [SONNET, "claude-haiku-4-5"]  # dearest first
    assert u["by_model"][0]["requests"] == 2
    assert len(u["recent"]) == 3 and u["recent"][0]["model"] == "claude-haiku-4-5"  # newest first
    assert "secret prompt" not in r.text and "Mock reply" not in r.text

    guest_c = await make_client()
    guest = await signup(guest_c, "riya@example.com", "Riya")
    await run_sql("UPDATE grants SET guest_id = :u WHERE id = :g", u=guest["id"], g=g["grant_id"])
    assert (await guest_c.get(f"/api/grants/{g['grant_id']}/usage")).json()["requests"] == 3

    stranger = await make_client()
    await signup(stranger, "x@example.com", "X")
    assert (await stranger.get(f"/api/grants/{g['grant_id']}/usage")).status_code == 404


async def _alerts(c):
    r = await c.get("/api/notifications")
    assert r.status_code == 200
    return r.json()


async def test_budget_and_time_alerts_for_both_sides(client, make_client):
    owner = await signup(client)
    guest_c = await make_client()
    guest = await signup(guest_c, "riya@example.com", "Riya")
    g = await make_grant(owner_id=owner["id"])
    await run_sql("UPDATE grants SET guest_id = :u WHERE id = :g", u=guest["id"], g=g["grant_id"])

    assert (await _alerts(client)) == {"unread": 0, "items": []}

    await run_sql("UPDATE grants SET spent_micro = budget_micro * 0.85 WHERE id = :g", g=g["grant_id"])
    a = await _alerts(client)
    assert a["unread"] == 1 and a["items"][0]["kind"] == "budget_80"
    assert a["items"][0]["title"] == "Riya has used 80% of the budget"
    b = await _alerts(guest_c)
    assert b["items"][0]["title"] == "80% of your budget is used"

    # Loading again doesn't duplicate.
    assert (await _alerts(client))["unread"] == 1

    # Time: 80% elapsed, then over.
    await run_sql("UPDATE grants SET starts_at = now() - interval '9 hours', ends_at = now() + interval '1 hour' WHERE id = :g",
                  g=g["grant_id"])
    assert {i["kind"] for i in (await _alerts(client))["items"]} == {"budget_80", "time_80"}
    await run_sql("UPDATE grants SET ends_at = now() - interval '1 minute' WHERE id = :g", g=g["grant_id"])
    assert "time_up" in {i["kind"] for i in (await _alerts(client))["items"]}

    # Mark read.
    assert (await client.post("/api/notifications/read")).status_code == 204
    a = await _alerts(client)
    assert a["unread"] == 0 and all(i["read"] for i in a["items"])
    assert (await _alerts(guest_c))["unread"] >= 1  # the guest's own alerts are separate


async def test_top_up_and_extend_rearm_alerts(client):
    owner = await signup(client)
    g = await make_grant(owner_id=owner["id"])
    await run_sql("UPDATE grants SET spent_micro = budget_micro WHERE id = :g", g=g["grant_id"])
    assert {i["kind"] for i in (await _alerts(client))["items"]} == {"budget_used_up"}
    r = await client.post(f"/api/grants/{g['grant_id']}/topup", json={"amount_usd": "5"})
    assert r.status_code == 200
    assert (await _alerts(client))["items"] == []  # cleared; spent is now 50%

    await run_sql("UPDATE grants SET ends_at = now() - interval '1 minute' WHERE id = :g", g=g["grant_id"])
    assert "time_up" in {i["kind"] for i in (await _alerts(client))["items"]}
    assert (await client.post(f"/api/grants/{g['grant_id']}/extend", json={"add_minutes": 600})).status_code == 200
    assert "time_up" not in {i["kind"] for i in (await _alerts(client))["items"]}


async def test_guest_hears_about_revoke_owner_does_not(client, make_client):
    owner = await signup(client)
    guest_c = await make_client()
    guest = await signup(guest_c, "riya@example.com", "Riya")
    g = await make_grant(owner_id=owner["id"])
    await run_sql("UPDATE grants SET guest_id = :u WHERE id = :g", u=guest["id"], g=g["grant_id"])
    await client.post(f"/api/grants/{g['grant_id']}/revoke")
    assert [i["kind"] for i in (await _alerts(guest_c))["items"]] == ["revoked"]
    assert (await _alerts(client))["items"] == []
