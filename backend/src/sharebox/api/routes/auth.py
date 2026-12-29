"""Sign up, sign in, sign out, current user, CSRF token."""

import asyncio
import re
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from sharebox.api.deps import DB, CurrentUser
from sharebox.api.schemas import CsrfOut, LoginIn, SignupIn, UserOut
from sharebox.config import get_settings
from sharebox.core import ratelimit
from sharebox.core.security import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    hash_password,
    hash_token,
    new_token,
    verify_password,
)
from sharebox.models import Session, User

router = APIRouter(prefix="/api/auth", tags=["auth"])


def set_csrf_cookie(response: Response) -> str:
    """Double-submit CSRF token: readable by the page's JS, echoed back in a header."""
    token = new_token()
    response.set_cookie(
        CSRF_COOKIE,
        token,
        httponly=False,
        secure=get_settings().cookie_secure,
        samesite="lax",
        path="/",
    )
    return token


async def _start_session(db: DB, response: Response, user: User) -> None:
    s = get_settings()
    # Tidy up: sessions that have ended and finished rate-limit windows.
    await db.execute(delete(Session).where(Session.expires_at < datetime.now(UTC)))
    await ratelimit.drop_expired(db)
    token = new_token()
    db.add(
        Session(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=datetime.now(UTC) + timedelta(hours=s.session_ttl_hours),
        )
    )
    await db.commit()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",
        max_age=s.session_ttl_hours * 3600,
        path="/",
    )
    # Rotate the CSRF token at every sign-in.
    set_csrf_cookie(response)


@router.get("/csrf", response_model=CsrfOut)
async def csrf(response: Response) -> CsrfOut:
    return CsrfOut(csrf_token=set_csrf_cookie(response))


def make_handle(name: str) -> str:
    """Public handle for the request-access link, e.g. "aman-k3f9a2"."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:20].strip("-") or "user"
    return f"{slug}-{secrets.token_hex(3)}"


@router.post("/signup", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def signup(body: SignupIn, request: Request, db: DB, response: Response) -> User:
    await ratelimit.check(db, (ratelimit.SIGNUP_IP, ratelimit.client_ip(request)))
    email = body.email.lower()
    if (await db.execute(select(User.id).where(User.email == email))).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists.")
    user = User(
        email=email,
        handle=make_handle(body.name),
        name=body.name,
        password_hash=await asyncio.to_thread(hash_password, body.password.get_secret_value()),
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:  # lost a race on the same email (or a 1-in-16M handle clash)
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists.")
    await _start_session(db, response, user)
    return user


@router.post("/login", response_model=UserOut)
async def login(body: LoginIn, request: Request, db: DB, response: Response) -> User:
    email, ip = body.email.lower(), ratelimit.client_ip(request)
    pair = f"{ip}|{email}"
    await ratelimit.check(
        db, (ratelimit.LOGIN_PAIR, pair), (ratelimit.LOGIN_IP, ip), (ratelimit.LOGIN_EMAIL, email)
    )
    user = (
        await db.execute(select(User).where(User.email == email))
    ).scalar_one_or_none()
    # In a thread: password hashing is slow on purpose and would hold up every other request.
    ok = await asyncio.to_thread(
        verify_password, user.password_hash if user else None, body.password.get_secret_value()
    )
    if not ok:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password.")
    assert user is not None
    await ratelimit.clear(db, ratelimit.LOGIN_PAIR, pair)
    await _start_session(db, response, user)
    return user


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(request: Request, db: DB, response: Response) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        await db.execute(delete(Session).where(Session.token_hash == hash_token(token)))
        await db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/")


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> User:
    return user
