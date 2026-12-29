"""Grant rules shared by the App API (and, from Milestone 3, the gateway)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from sharebox.api.schemas import GrantOut, GrantTerms, KeyRef, PersonOut
from sharebox.config import get_settings
from sharebox.models import AuditLog, Grant, GrantProviderKey, ProviderKey, User

MICRO = 1_000_000
MAX_GRANT_SECONDS = 365 * 24 * 3600


def now() -> datetime:
    return datetime.now(UTC)


def usd_to_micro(amount: Decimal) -> int:
    return int((amount * MICRO).to_integral_value())


def effective_status(g: Grant, at: datetime | None = None) -> str:
    """pending | active | paused | expired | exhausted | revoked."""
    at = at or now()
    if g.status == "revoked":
        return "revoked"
    if g.status == "pending":
        return "expired" if g.invite_expires_at and at >= g.invite_expires_at else "pending"
    if g.ends_at and at >= g.ends_at:
        return "expired"
    if g.spent_micro >= g.budget_micro:
        return "exhausted"
    return g.status


def resolve_end(terms: GrantTerms, start: datetime) -> tuple[datetime | None, int | None]:
    """Return (ends_at, duration_seconds) from the terms. Exactly one is set by the schema."""
    if terms.ends_at is not None:
        if terms.ends_at <= start:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "End time must be in the future.")
        if (terms.ends_at - start).total_seconds() > MAX_GRANT_SECONDS:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Grants can last at most a year.")
        return terms.ends_at, None
    assert terms.duration_minutes is not None
    return None, terms.duration_minutes * 60


async def owner_key_links(
    db: AsyncSession, owner: User, key_ids: list[uuid.UUID]
) -> list[GrantProviderKey]:
    """Check the chosen keys belong to the owner, are active, and are one per provider."""
    rows = list(
        (
            await db.execute(
                select(ProviderKey).where(
                    ProviderKey.id.in_(key_ids),
                    ProviderKey.owner_id == owner.id,
                    ProviderKey.status == "active",
                )
            )
        ).scalars()
    )
    if len(rows) != len(set(key_ids)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "One or more keys weren't found.")
    providers = [k.provider for k in rows]
    if len(providers) != len(set(providers)):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Pick at most one key per provider."
        )
    return [GrantProviderKey(provider=k.provider, provider_key_id=k.id) for k in rows]


def audit(db: AsyncSession, actor: User, action: str, grant: Grant, **details) -> None:
    db.add(
        AuditLog(
            actor_id=actor.id, action=action, target_type="grant", target_id=grant.id, details=details
        )
    )


def person(u: User | None) -> PersonOut | None:
    return PersonOut(id=u.id, name=u.name, handle=u.handle) if u else None


def grant_out(g: Grant, viewer: User) -> GrantOut:
    """Serialize a grant for its owner or its guest.

    The guest sees which providers they can use, never which of the owner's keys serve them.
    """
    is_owner = g.owner_id == viewer.id
    active_keys = [k for k in g.guest_keys if k.revoked_at is None and k.kind == "tool"]
    return GrantOut(
        id=g.id,
        role="owner" if is_owner else "guest",
        label=g.label,
        status=effective_status(g),
        owner=person(g.owner),
        guest=person(g.guest),
        budget_micro=g.budget_micro,
        spent_micro=g.spent_micro,
        reserved_micro=g.reserved_micro,
        remaining_micro=max(0, g.budget_micro - g.spent_micro - g.reserved_micro),
        starts_at=g.starts_at,
        ends_at=g.ends_at,
        duration_seconds=g.duration_seconds,
        providers=[link.provider for link in g.key_links],
        keys=(
            [
                KeyRef(
                    provider=link.provider,
                    label=link.provider_key.label,
                    last4=link.provider_key.last4,
                    deleted=link.provider_key.status != "active",
                )
                for link in g.key_links
            ]
            if is_owner
            else None
        ),
        allowed_models=list(g.allowed_models or []),
        rate_limit_per_min=g.rate_limit_per_min,
        guest_key_prefix=active_keys[0].prefix if active_keys else None,
        invite_expires_at=g.invite_expires_at if g.status == "pending" else None,
        created_at=g.created_at,
    )


async def reload(db: AsyncSession, grant_id: uuid.UUID) -> Grant:
    """Fresh copy with every relationship (including nested ones) eagerly loaded.

    `session.refresh()` doesn't follow nested selectin loads, which would then lazy-load
    outside the async context.
    """
    q = select(Grant).where(Grant.id == grant_id).execution_options(populate_existing=True)
    return (await db.execute(q)).scalar_one()


def invite_window() -> timedelta:
    return timedelta(hours=get_settings().invite_ttl_hours)
