"""Rate limits for the App API: sign-in, sign-up, key creation, access requests, invites.

Counts live in Postgres (fixed windows), so they hold across several API processes. Emails and IP
addresses are stored only as hashes. (Guests' model requests are limited per grant in the gateway.)
"""

import hashlib
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request, status
from sqlalchemy import delete, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from sharebox.models import AttemptCounter


@dataclass(frozen=True)
class Limit:
    name: str
    count: int
    minutes: int


# Sign-in is limited three ways: one address guessing at one account, one address trying many
# accounts, and many addresses guessing at one account. The last is loose on purpose, so a
# stranger can't easily lock someone out of their own account.
LOGIN_PAIR = Limit("login_pair", 10, 15)
LOGIN_IP = Limit("login_ip", 50, 15)
LOGIN_EMAIL = Limit("login_email", 100, 15)
SIGNUP_IP = Limit("signup_ip", 20, 60)
ADD_KEY = Limit("add_key", 20, 60)
ACCESS_REQUEST = Limit("access_request", 20, 60)
CREATE_INVITE = Limit("create_invite", 60, 60)
CLAIM_INVITE = Limit("claim_invite", 60, 60)
GUEST_KEY = Limit("guest_key", 20, 60)
WEB_KEY = Limit("web_key", 120, 60)
FIND_USER = Limit("find_user", 120, 60)


def client_ip(request: Request) -> str:
    """The caller's address. Behind a proxy, uvicorn fills this in from X-Forwarded-For, but only
    from proxies listed in FORWARDED_ALLOW_IPS, so callers can't choose their own."""
    return request.client.host if request.client else "unknown"


def _key(limit: Limit, subject: str) -> str:
    return hashlib.sha256(f"{limit.name}:{subject}".encode()).hexdigest()


async def check(db: AsyncSession, *hits: tuple[Limit, object]) -> None:
    """Count one attempt against each limit; raise 429 if any is over. Counting happens before the
    work it guards, so parallel attempts can't slip past. Commits, so call it first in a route."""
    now = datetime.now(UTC)
    wait = 0
    for limit, subject in hits:
        seconds = limit.minutes * 60
        start = datetime.fromtimestamp(now.timestamp() // seconds * seconds, UTC)
        ends = start + timedelta(seconds=seconds)
        stmt = (
            insert(AttemptCounter)
            .values(key=_key(limit, str(subject)), window_start=start, count=1, expires_at=ends)
            .on_conflict_do_update(
                index_elements=["key", "window_start"], set_={"count": AttemptCounter.count + 1}
            )
            .returning(AttemptCounter.count)
        )
        if (await db.execute(stmt)).scalar_one() > limit.count:
            wait = max(wait, math.ceil((ends - now).total_seconds()))
    await db.commit()
    if wait:
        minutes = math.ceil(wait / 60)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many attempts. Try again in {minutes} minute{'' if minutes == 1 else 's'}.",
            headers={"Retry-After": str(wait)},
        )


async def clear(db: AsyncSession, limit: Limit, subject: object) -> None:
    """Forget attempts, e.g. after a successful sign-in. The caller commits."""
    await db.execute(delete(AttemptCounter).where(AttemptCounter.key == _key(limit, str(subject))))


async def drop_expired(db: AsyncSession) -> None:
    """Remove finished windows. The caller commits."""
    await db.execute(delete(AttemptCounter).where(AttemptCounter.expires_at < func.now()))
