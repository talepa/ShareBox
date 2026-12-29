from conftest import signup

PASSWORD = "correct horse battery"


async def test_signup_signs_in(client):
    user = await signup(client)
    assert user["email"] == "aman@example.com"
    assert "password" not in user and "password_hash" not in user
    me = await client.get("/api/auth/me")
    assert me.status_code == 200 and me.json()["id"] == user["id"]


async def test_session_cookie_is_http_only(client):
    r = await client.post(
        "/api/auth/signup", json={"email": "a@example.com", "name": "A", "password": PASSWORD}
    )
    set_cookie = ", ".join(r.headers.get_list("set-cookie"))
    session_part = next(p for p in r.headers.get_list("set-cookie") if p.startswith("sb_session="))
    assert "HttpOnly" in session_part and "SameSite=lax" in session_part
    assert "sb_csrf=" in set_cookie  # CSRF token rotated at sign-in


async def test_email_is_case_insensitive_and_unique(client, make_client):
    await signup(client, email="Aman@Example.com")
    other = await make_client()
    r = await other.post(
        "/api/auth/signup", json={"email": "aman@example.com", "name": "B", "password": PASSWORD}
    )
    assert r.status_code == 409


async def test_login_logout(client, make_client):
    await signup(client)
    c2 = await make_client()
    assert (await c2.get("/api/auth/me")).status_code == 401
    bad = await c2.post("/api/auth/login", json={"email": "aman@example.com", "password": "wrong-password"})
    assert bad.status_code == 401 and bad.json()["detail"] == "Wrong email or password."
    unknown = await c2.post("/api/auth/login", json={"email": "nobody@example.com", "password": PASSWORD})
    assert unknown.status_code == 401 and unknown.json()["detail"] == "Wrong email or password."
    ok = await c2.post("/api/auth/login", json={"email": "AMAN@example.com", "password": PASSWORD})
    assert ok.status_code == 200
    assert (await c2.get("/api/auth/me")).status_code == 200
    assert (await c2.post("/api/auth/logout")).status_code == 204
    assert (await c2.get("/api/auth/me")).status_code == 401


async def test_logout_kills_session_server_side(client):
    await signup(client)
    token = client.cookies.get("sb_session")
    await client.post("/api/auth/logout")
    client.cookies.set("sb_session", token)  # replaying the old cookie must not work
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_state_changes_require_csrf(client):
    body = {"email": "a@example.com", "name": "A", "password": PASSWORD}
    # auth=None turns off the helper that copies the real token into the header.
    forged = await client.post("/api/auth/signup", json=body, headers={"x-csrf-token": "forged"}, auth=None)
    assert forged.status_code == 403
    missing = await client.post("/api/auth/signup", json=body, auth=None)
    assert missing.status_code == 403
    client.cookies.delete("sb_csrf")
    no_cookie = await client.post("/api/auth/signup", json=body, headers={"x-csrf-token": "anything"}, auth=None)
    assert no_cookie.status_code == 403
    # Signed-in actions are protected too.
    await client.get("/api/auth/csrf")
    await signup(client)
    r = await client.post("/api/auth/logout", headers={"x-csrf-token": "forged"}, auth=None)
    assert r.status_code == 403


async def test_validation_errors_do_not_echo_password(client):
    secret_short = "tiny-pw"
    r = await client.post(
        "/api/auth/signup", json={"email": "a@example.com", "name": "A", "password": secret_short}
    )
    assert r.status_code == 422
    assert secret_short not in r.text
