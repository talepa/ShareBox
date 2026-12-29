"""Milestone 6: web chat keys (short-lived, memory-only keys for the guest's web chat)."""

from conftest import make_grant, run_sql, signup, usage_rows


def bearer(key):
    return {"Authorization": f"Bearer {key}"}


def chat(model="claude-sonnet-4-5", **extra):
    return {"model": model, "messages": [{"role": "user", "content": "hi"}], **extra}


async def _guest_grant(client, make_client):
    owner = await signup(client)
    guest_c = await make_client()
    guest = await signup(guest_c, "riya@example.com", "Riya")
    g = await make_grant(owner_id=owner["id"])
    await run_sql("UPDATE grants SET guest_id = :u WHERE id = :g", u=guest["id"], g=g["grant_id"])
    return g, guest_c


async def test_web_key_works_on_the_gateway_and_is_metered(gw, client, make_client):
    g, guest_c = await _guest_grant(client, make_client)
    r = await guest_c.post(f"/api/grants/{g['grant_id']}/web-key")
    assert r.status_code == 201
    web = r.json()["key"]
    assert web.startswith("sk-share-") and r.json()["expires_at"]

    resp = await gw.post("/v1/chat/completions", headers=bearer(web), json=chat(stream=True))
    assert resp.status_code == 200
    models = (await gw.get("/v1/models", headers=bearer(web))).json()["data"]
    assert models
    (u,) = await usage_rows(g["grant_id"])
    assert u["status"] == "ok" and u["cost_micro"] > 0


async def test_only_the_guest_of_an_active_grant_gets_one(client, make_client):
    g, guest_c = await _guest_grant(client, make_client)
    assert (await client.post(f"/api/grants/{g['grant_id']}/web-key")).status_code == 404  # the owner
    await run_sql("UPDATE grants SET status = 'paused' WHERE id = :g", g=g["grant_id"])
    r = await guest_c.post(f"/api/grants/{g['grant_id']}/web-key")
    assert r.status_code == 409 and "paused" in r.json()["detail"]


async def test_tool_key_and_web_key_dont_replace_each_other(gw, client, make_client):
    g, guest_c = await _guest_grant(client, make_client)
    tool = (await guest_c.post(f"/api/grants/{g['grant_id']}/key")).json()["key"]
    web = (await guest_c.post(f"/api/grants/{g['grant_id']}/web-key")).json()["key"]
    tool2 = (await guest_c.post(f"/api/grants/{g['grant_id']}/key")).json()["key"]
    assert (await gw.post("/v1/chat/completions", headers=bearer(web), json=chat())).status_code == 200
    assert (await gw.post("/v1/chat/completions", headers=bearer(tool), json=chat())).status_code == 401
    assert (await gw.post("/v1/chat/completions", headers=bearer(tool2), json=chat())).status_code == 200
    # The guest's key display shows the tool key, never a web key.
    shown = (await guest_c.get(f"/api/grants/{g['grant_id']}")).json()["guest_key_prefix"]
    assert tool2.startswith(shown)


async def test_expired_web_key_is_refused(gw, client, make_client):
    g, guest_c = await _guest_grant(client, make_client)
    web = (await guest_c.post(f"/api/grants/{g['grant_id']}/web-key")).json()["key"]
    await run_sql("UPDATE guest_keys SET expires_at = now() - interval '1 second' WHERE kind = 'web'")
    r = await gw.post("/v1/chat/completions", headers=bearer(web), json=chat())
    assert r.status_code == 401 and r.json()["error"]["code"] == "expired_api_key"


async def test_revoking_the_grant_stops_web_chat_too(gw, client, make_client):
    g, guest_c = await _guest_grant(client, make_client)
    web = (await guest_c.post(f"/api/grants/{g['grant_id']}/web-key")).json()["key"]
    await client.post(f"/api/grants/{g['grant_id']}/revoke")
    assert (await gw.post("/v1/chat/completions", headers=bearer(web), json=chat())).status_code in (401, 403)
