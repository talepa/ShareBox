"""Milestone 2: access requests, grants, invites, guest keys, owner controls."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from conftest import add_key_direct, run_sql, signup
from sharebox.core.security import hash_token
from sharebox.db import get_session
from sharebox.models import AuditLog, GuestKey

TERMS = {"budget_usd": "5.00", "duration_minutes": 180, "rate_limit_per_min": 20}


@pytest.fixture
async def people(client, make_client):
    """Owner (with an Anthropic and an OpenAI key), guest, and an unrelated third user."""
    owner = await signup(client, "owner@example.com", "Aman Owner")
    gc = await make_client()
    guest = await signup(gc, "guest@example.com", "Friend")
    tc = await make_client()
    third = await signup(tc, "third@example.com", "Stranger")
    keys = {
        "anthropic": await add_key_direct(owner["id"], "anthropic", "Work"),
        "openai": await add_key_direct(owner["id"], "openai", "Personal"),
    }
    return {"oc": client, "owner": owner, "gc": gc, "guest": guest, "tc": tc, "third": third, "keys": keys}


async def _request_and_approve(p, **overrides):
    r = await p["gc"].post("/api/requests", json={"owner_handle": p["owner"]["handle"], "note": "for a hackathon"})
    assert r.status_code == 201, r.text
    terms = {**TERMS, "provider_key_ids": [p["keys"]["anthropic"]], **overrides}
    a = await p["oc"].post(f"/api/requests/{r.json()['id']}/approve", json=terms)
    assert a.status_code == 201, a.text
    return a.json()


async def _rows(model, *where):
    async for db in get_session():
        return list((await db.execute(select(model).where(*where))).scalars())


# ---- requests -----------------------------------------------------------------------------


async def test_handles_and_lookup(people):
    assert people["owner"]["handle"].startswith("aman-owner-")
    found = await people["gc"].get(f"/api/users/{people['owner']['handle']}")
    assert found.status_code == 200 and found.json()["name"] == "Aman Owner"
    assert "email" not in found.json()
    assert (await people["gc"].get("/api/users/nobody-000000")).status_code == 404


async def test_request_approve_flow(people):
    p = people
    r = await p["gc"].post("/api/requests", json={"owner_handle": p["owner"]["handle"], "note": "please"})
    assert r.status_code == 201
    dup = await p["gc"].post("/api/requests", json={"owner_handle": p["owner"]["handle"]})
    assert dup.status_code == 409
    self_req = await p["oc"].post("/api/requests", json={"owner_handle": p["owner"]["handle"]})
    assert self_req.status_code == 422

    incoming = (await p["oc"].get("/api/requests/incoming")).json()
    assert [x["note"] for x in incoming] == ["please"] and incoming[0]["guest"]["name"] == "Friend"
    assert "email" not in str(incoming)
    assert (await p["tc"].get("/api/requests/incoming")).json() == []

    # Only the owner can approve; the guest and strangers get 404.
    req_id = r.json()["id"]
    terms = {**TERMS, "provider_key_ids": [p["keys"]["anthropic"], p["keys"]["openai"]],
             "allowed_models": ["claude-sonnet-4-5", " ", "claude-sonnet-4-5"]}
    assert (await p["gc"].post(f"/api/requests/{req_id}/approve", json=terms)).status_code == 404
    assert (await p["tc"].post(f"/api/requests/{req_id}/approve", json=terms)).status_code == 404

    a = await p["oc"].post(f"/api/requests/{req_id}/approve", json=terms)
    assert a.status_code == 201, a.text
    g = a.json()
    assert g["status"] == "active" and g["budget_micro"] == 5_000_000 and g["spent_micro"] == 0
    assert g["providers"] == ["anthropic", "openai"] and g["allowed_models"] == ["claude-sonnet-4-5"]
    assert g["guest"]["name"] == "Friend" and g["rate_limit_per_min"] == 20
    ends = datetime.fromisoformat(g["ends_at"])
    assert timedelta(minutes=179) < ends - datetime.now(UTC) <= timedelta(minutes=180)

    again = await p["oc"].post(f"/api/requests/{req_id}/approve", json=terms)
    assert again.status_code == 409
    out = (await p["gc"].get("/api/requests/outgoing")).json()
    assert out[0]["status"] == "approved" and out[0]["grant_id"] == g["id"]


async def test_decline_and_cancel(people):
    p = people
    r1 = (await p["gc"].post("/api/requests", json={"owner_handle": p["owner"]["handle"]})).json()
    assert (await p["gc"].post(f"/api/requests/{r1['id']}/decline")).status_code == 404  # guest can't decline
    d = await p["oc"].post(f"/api/requests/{r1['id']}/decline")
    assert d.status_code == 200 and d.json()["status"] == "declined"
    r2 = (await p["gc"].post("/api/requests", json={"owner_handle": p["owner"]["handle"]})).json()
    assert (await p["oc"].post(f"/api/requests/{r2['id']}/cancel")).status_code == 404  # owner can't cancel
    c = await p["gc"].post(f"/api/requests/{r2['id']}/cancel")
    assert c.status_code == 200 and c.json()["status"] == "cancelled"


@pytest.mark.parametrize(
    "bad,fragment",
    [
        ({"budget_usd": "0"}, "budget_usd"),
        ({"budget_usd": "10000.01"}, "budget_usd"),
        ({"budget_usd": "1.234"}, "budget_usd"),
        ({"duration_minutes": None}, "duration or an end time"),
        ({"ends_at": "2030-01-01T00:00:00+00:00"}, "duration or an end time"),
        ({"duration_minutes": 2}, "duration_minutes"),
        ({"rate_limit_per_min": 0}, "rate_limit_per_min"),
        ({"provider_key_ids": []}, "provider_key_ids"),
        ({"allowed_models": ["has space"]}, "spaces"),
    ],
)
async def test_terms_validation(people, bad, fragment):
    p = people
    r = (await p["gc"].post("/api/requests", json={"owner_handle": p["owner"]["handle"]})).json()
    terms = {**TERMS, "provider_key_ids": [p["keys"]["anthropic"]], **bad}
    a = await p["oc"].post(f"/api/requests/{r['id']}/approve", json=terms)
    assert a.status_code == 422 and fragment in a.text


async def test_terms_key_rules(people):
    p = people
    r = (await p["gc"].post("/api/requests", json={"owner_handle": p["owner"]["handle"]})).json()
    url = f"/api/requests/{r['id']}/approve"
    # Someone else's key
    third_key = await add_key_direct(p["third"]["id"], "anthropic")
    a = await p["oc"].post(url, json={**TERMS, "provider_key_ids": [third_key]})
    assert a.status_code == 422 and "weren't found" in a.json()["detail"]
    # Two keys for the same provider
    second = await add_key_direct(p["owner"]["id"], "anthropic", "Second")
    a = await p["oc"].post(url, json={**TERMS, "provider_key_ids": [p["keys"]["anthropic"], second]})
    assert a.status_code == 422 and "one key per provider" in a.json()["detail"]
    # Past end time
    past = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    a = await p["oc"].post(url, json={**TERMS, "duration_minutes": None, "ends_at": past,
                                      "provider_key_ids": [p["keys"]["anthropic"]]})
    assert a.status_code == 422 and "future" in a.json()["detail"]
    # Fixed end time works
    end = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    a = await p["oc"].post(url, json={**TERMS, "duration_minutes": None, "ends_at": end,
                                      "provider_key_ids": [p["keys"]["anthropic"]]})
    assert a.status_code == 201


# ---- visibility -----------------------------------------------------------------------------


async def test_owner_and_guest_views(people):
    p = people
    g = await _request_and_approve(p)
    owner_view = (await p["oc"].get(f"/api/grants/{g['id']}")).json()
    guest_view = (await p["gc"].get(f"/api/grants/{g['id']}")).json()
    assert owner_view["role"] == "owner" and owner_view["keys"][0]["label"] == "Work"
    assert guest_view["role"] == "guest" and guest_view["keys"] is None  # guest never sees owner key details
    assert guest_view["providers"] == ["anthropic"]
    assert [x["id"] for x in (await p["oc"].get("/api/grants/owned")).json()] == [g["id"]]
    assert [x["id"] for x in (await p["gc"].get("/api/grants/received")).json()] == [g["id"]]


async def test_strangers_see_nothing(people):
    p = people
    g = await _request_and_approve(p)
    assert (await p["tc"].get(f"/api/grants/{g['id']}")).status_code == 404
    assert (await p["tc"].get("/api/grants/received")).json() == []
    assert (await p["tc"].get("/api/grants/owned")).json() == []
    for action in ("pause", "resume", "revoke"):
        assert (await p["tc"].post(f"/api/grants/{g['id']}/{action}")).status_code == 404
    assert (await p["tc"].post(f"/api/grants/{g['id']}/key")).status_code == 404


async def test_guest_cannot_use_owner_controls(people):
    p = people
    g = await _request_and_approve(p)
    for action, body in [("pause", None), ("revoke", None), ("topup", {"amount_usd": "100"}),
                         ("extend", {"add_minutes": 600})]:
        r = await p["gc"].post(f"/api/grants/{g['id']}/{action}", json=body)
        assert r.status_code == 404, action
    assert (await p["gc"].get(f"/api/grants/{g['id']}")).json()["status"] == "active"


async def test_guest_cannot_see_other_guests_grants(people, make_client):
    p = people
    await _request_and_approve(p)
    other_c = await make_client()
    await signup(other_c, "other-guest@example.com", "Other")
    r = (await other_c.post("/api/requests", json={"owner_handle": p["owner"]["handle"]})).json()
    g2 = (await p["oc"].post(f"/api/requests/{r['id']}/approve",
                             json={**TERMS, "provider_key_ids": [p["keys"]["openai"]]})).json()
    assert (await p["gc"].get(f"/api/grants/{g2['id']}")).status_code == 404
    assert len((await p["gc"].get("/api/grants/received")).json()) == 1
    assert len((await p["oc"].get("/api/grants/owned")).json()) == 2


# ---- guest key -------------------------------------------------------------------------------


async def test_guest_key_issued_once_hashed_and_rotatable(people):
    p = people
    g = await _request_and_approve(p)
    assert (await p["oc"].post(f"/api/grants/{g['id']}/key")).status_code == 404  # owner can't get it

    r = await p["gc"].post(f"/api/grants/{g['id']}/key")
    assert r.status_code == 201
    body = r.json()
    key = body["key"]
    assert key.startswith("sk-share-") and len(key) > 40
    assert body["anthropic_base_url"] == "http://localhost:8001"
    assert body["openai_base_url"] == "http://localhost:8001/v1"

    (row,) = await _rows(GuestKey, GuestKey.grant_id == g["id"])
    assert row.key_hash == hash_token(key) and key not in row.key_hash and row.prefix == key[:13]

    # The full key never shows up again, for either side.
    for c in (p["oc"], p["gc"]):
        for path in (f"/api/grants/{g['id']}", "/api/grants/owned", "/api/grants/received"):
            assert key not in (await c.get(path)).text
    assert (await p["gc"].get(f"/api/grants/{g['id']}")).json()["guest_key_prefix"] == key[:13]

    # Re-issuing replaces the old key.
    key2 = (await p["gc"].post(f"/api/grants/{g['id']}/key")).json()["key"]
    assert key2 != key
    rows = await _rows(GuestKey, GuestKey.grant_id == g["id"])
    assert sorted(r.revoked_at is None for r in rows) == [False, True]
    audits = [a.details for a in await _rows(AuditLog, AuditLog.action == "guest_key.issued")]
    assert key not in str(audits) and key2 not in str(audits)


# ---- owner controls --------------------------------------------------------------------------


async def test_pause_resume(people):
    p = people
    g = await _request_and_approve(p)
    url = f"/api/grants/{g['id']}"
    assert (await p["oc"].post(f"{url}/resume")).status_code == 409
    assert (await p["oc"].post(f"{url}/pause")).json()["status"] == "paused"
    assert (await p["gc"].get(url)).json()["status"] == "paused"
    assert (await p["oc"].post(f"{url}/pause")).status_code == 409
    assert (await p["oc"].post(f"{url}/resume")).json()["status"] == "active"


async def test_extend_and_top_up(people):
    p = people
    g = await _request_and_approve(p)
    url = f"/api/grants/{g['id']}"
    before = datetime.fromisoformat(g["ends_at"])
    ext = (await p["oc"].post(f"{url}/extend", json={"add_minutes": 60})).json()
    assert datetime.fromisoformat(ext["ends_at"]) - before == timedelta(minutes=60)
    assert (await p["oc"].post(f"{url}/extend", json={"add_minutes": 1, "ends_at": ext["ends_at"]})).status_code == 422
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    assert (await p["oc"].post(f"{url}/extend", json={"ends_at": past})).status_code == 422

    top = (await p["oc"].post(f"{url}/topup", json={"amount_usd": "2.50"})).json()
    assert top["budget_micro"] == 7_500_000 and top["remaining_micro"] == 7_500_000


async def test_expired_and_exhausted_are_derived_and_recoverable(people):
    p = people
    g = await _request_and_approve(p)
    url = f"/api/grants/{g['id']}"

    await run_sql("UPDATE grants SET ends_at = now() - interval '1 minute' WHERE id = :id", id=g["id"])
    assert (await p["gc"].get(url)).json()["status"] == "expired"
    assert (await p["gc"].post(f"{url}/key")).status_code == 409  # no key for an expired grant
    ext = (await p["oc"].post(f"{url}/extend", json={"add_minutes": 30})).json()
    assert ext["status"] == "active"  # extending from now brings it back
    assert timedelta(minutes=29) < datetime.fromisoformat(ext["ends_at"]) - datetime.now(UTC) <= timedelta(minutes=30)

    await run_sql("UPDATE grants SET spent_micro = budget_micro WHERE id = :id", id=g["id"])
    assert (await p["gc"].get(url)).json()["status"] == "exhausted"
    top = (await p["oc"].post(f"{url}/topup", json={"amount_usd": "1"})).json()
    assert top["status"] == "active" and top["remaining_micro"] == 1_000_000


async def test_revoke_is_final_and_kills_guest_keys(people):
    p = people
    g = await _request_and_approve(p)
    url = f"/api/grants/{g['id']}"
    await p["gc"].post(f"{url}/key")
    r = await p["oc"].post(f"{url}/revoke")
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    assert all(k.revoked_at is not None for k in await _rows(GuestKey, GuestKey.grant_id == g["id"]))
    assert (await p["gc"].get(url)).json()["status"] == "revoked"
    assert (await p["gc"].post(f"{url}/key")).status_code == 409
    for action, body in [("pause", None), ("resume", None), ("revoke", None),
                         ("extend", {"add_minutes": 5}), ("topup", {"amount_usd": "1"})]:
        assert (await p["oc"].post(f"{url}/{action}", json=body)).status_code == 409, action
    actions = {a.action for a in await _rows(AuditLog, AuditLog.target_id == g["id"])}
    assert {"grant.created_from_request", "guest_key.issued", "grant.revoked"} <= actions


# ---- invites ----------------------------------------------------------------------------------


async def _invite(p, **overrides):
    body = {**TERMS, "label": "Hackathon", "provider_key_ids": [p["keys"]["anthropic"]], **overrides}
    r = await p["oc"].post("/api/grants", json=body)
    assert r.status_code == 201, r.text
    return r.json()


async def test_invite_create_preview_claim(people):
    p = people
    inv = await _invite(p)
    token = inv["invite_token"]
    assert token.startswith("inv_") and inv["grant"]["status"] == "pending" and inv["grant"]["guest"] is None
    assert inv["grant"]["ends_at"] is None and inv["grant"]["duration_seconds"] == 180 * 60
    assert token not in (await p["oc"].get("/api/grants/owned")).text  # only shown once

    prev = await p["gc"].get(f"/api/invites/{token}")
    assert prev.status_code == 200
    assert prev.json()["owner"]["name"] == "Aman Owner" and prev.json()["budget_micro"] == 5_000_000
    assert "keys" not in prev.json()

    assert (await p["oc"].post(f"/api/invites/{token}/claim")).status_code == 422  # owner can't claim
    c = await p["gc"].post(f"/api/invites/{token}/claim")
    assert c.status_code == 200, c.text
    g = c.json()
    assert g["status"] == "active" and g["guest"]["name"] == "Friend" and g["role"] == "guest"
    # The clock starts at claim time.
    assert timedelta(minutes=179) < datetime.fromisoformat(g["ends_at"]) - datetime.now(UTC) <= timedelta(minutes=180)

    # Single use
    assert (await p["tc"].post(f"/api/invites/{token}/claim")).status_code == 404
    assert (await p["tc"].get(f"/api/invites/{token}")).status_code == 404


async def test_invite_expiry_and_revoke(people):
    p = people
    inv = await _invite(p)
    await run_sql("UPDATE grants SET invite_expires_at = now() - interval '1 second' WHERE id = :id",
                  id=inv["grant"]["id"])
    assert (await p["gc"].get(f"/api/invites/{inv['invite_token']}")).json()["status"] == "expired"
    assert (await p["gc"].post(f"/api/invites/{inv['invite_token']}/claim")).status_code == 410

    inv2 = await _invite(p)
    await p["oc"].post(f"/api/grants/{inv2['grant']['id']}/revoke")
    assert (await p["gc"].post(f"/api/invites/{inv2['invite_token']}/claim")).status_code == 404


async def test_invite_with_fixed_end_and_pending_extend(people):
    p = people
    end = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)
    inv = await _invite(p, duration_minutes=None, ends_at=end.isoformat())
    gid = inv["grant"]["id"]
    ext = (await p["oc"].post(f"/api/grants/{gid}/extend", json={"add_minutes": 60})).json()
    assert datetime.fromisoformat(ext["ends_at"]) == end + timedelta(minutes=60)

    inv2 = await _invite(p)
    ext2 = (await p["oc"].post(f"/api/grants/{inv2['grant']['id']}/extend", json={"add_minutes": 20})).json()
    assert ext2["duration_seconds"] == 200 * 60 and ext2["ends_at"] is None

    g = (await p["gc"].post(f"/api/invites/{inv['invite_token']}/claim")).json()
    assert datetime.fromisoformat(g["ends_at"]) == end + timedelta(minutes=60)


async def test_invite_requires_sign_in(people, make_client):
    inv = await _invite(people)
    anon = await make_client()
    assert (await anon.get(f"/api/invites/{inv['invite_token']}")).status_code == 401
    assert (await anon.post(f"/api/invites/{inv['invite_token']}/claim")).status_code == 401
