"""Grants: list, create via invite link, owner controls, guest key issue, invite claim.

Visibility: a grant is visible only to its owner and its guest; everyone else gets 404.
Owner-only actions return 404 to the guest too, so they reveal nothing.
"""

import uuid
from datetime import timedelta

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import delete, or_, select

from sharebox.api.deps import DB, CurrentUser
from sharebox.api.schemas import (
    CreateGrantIn,
    ExtendIn,
    GrantOut,
    GuestKeyOut,
    InviteCreatedOut,
    InvitePreviewOut,
    TopUpIn,
    WebKeyOut,
)
from sharebox.config import get_settings
from sharebox.core import ratelimit
from sharebox.core.guest_keys import new_guest_key, new_invite_token
from sharebox.core.security import hash_token
from sharebox.grants import (
    MAX_GRANT_SECONDS,
    audit,
    effective_status,
    grant_out,
    invite_window,
    now,
    owner_key_links,
    person,
    reload,
    resolve_end,
    usd_to_micro,
)
from sharebox.models import Grant, GuestKey, Notification, User

router = APIRouter(tags=["grants"])
MAX_BUDGET_MICRO = 100_000 * 1_000_000


async def _load(db: DB, grant_id: uuid.UUID, user: User, *, owner_only: bool, lock: bool) -> Grant:
    q = select(Grant).where(Grant.id == grant_id).execution_options(populate_existing=True)
    if owner_only:
        q = q.where(Grant.owner_id == user.id)
    else:
        q = q.where(or_(Grant.owner_id == user.id, Grant.guest_id == user.id))
    if lock:
        q = q.with_for_update(of=Grant)
    g = (await db.execute(q)).scalar_one_or_none()
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Grant not found.")
    return g


async def _reload_out(db: DB, g: Grant, user: User) -> GrantOut:
    return grant_out(await reload(db, g.id), user)


async def _rearm(db: DB, g: Grant, kinds: tuple[str, ...]) -> None:
    """More time or money: clear those alerts so they can fire again later."""
    await db.execute(delete(Notification).where(Notification.grant_id == g.id, Notification.kind.in_(kinds)))


# ---- lists ---------------------------------------------------------------------------


@router.get("/api/grants/owned", response_model=list[GrantOut])
async def owned(user: CurrentUser, db: DB) -> list[GrantOut]:
    rows = await db.execute(
        select(Grant).where(Grant.owner_id == user.id).order_by(Grant.created_at.desc()).limit(200)
    )
    return [grant_out(g, user) for g in rows.scalars()]


@router.get("/api/grants/received", response_model=list[GrantOut])
async def received(user: CurrentUser, db: DB) -> list[GrantOut]:
    rows = await db.execute(
        select(Grant).where(Grant.guest_id == user.id).order_by(Grant.created_at.desc()).limit(200)
    )
    return [grant_out(g, user) for g in rows.scalars()]


@router.get("/api/grants/{grant_id}", response_model=GrantOut)
async def get_grant(grant_id: uuid.UUID, user: CurrentUser, db: DB) -> GrantOut:
    return grant_out(await _load(db, grant_id, user, owner_only=False, lock=False), user)


# ---- create via invite link ----------------------------------------------------------


@router.post("/api/grants", response_model=InviteCreatedOut, status_code=status.HTTP_201_CREATED)
async def create_invite(body: CreateGrantIn, user: CurrentUser, db: DB) -> InviteCreatedOut:
    await ratelimit.check(db, (ratelimit.CREATE_INVITE, user.id))
    links = await owner_key_links(db, user, body.provider_key_ids)
    t = now()
    ends_at, duration = resolve_end(body, t)
    token, token_hash = new_invite_token()
    g = Grant(
        owner_id=user.id,
        label=body.label.strip(),
        budget_micro=usd_to_micro(body.budget_usd),
        spent_micro=0,
        reserved_micro=0,
        ends_at=ends_at,
        duration_seconds=duration,
        allowed_models=body.allowed_models,
        rate_limit_per_min=body.rate_limit_per_min,
        status="pending",
        invite_token_hash=token_hash,
        invite_expires_at=t + invite_window(),
        key_links=links,
    )
    db.add(g)
    await db.flush()
    audit(db, user, "grant.invite_created", g, budget_micro=g.budget_micro,
          providers=[link.provider for link in links])
    await db.commit()
    return InviteCreatedOut(grant=await _reload_out(db, g, user), invite_token=token)


async def _by_invite(db: DB, token: str, *, lock: bool) -> Grant:
    q = select(Grant).where(Grant.invite_token_hash == hash_token(token))
    if lock:
        q = q.with_for_update(of=Grant)
    g = (await db.execute(q)).scalar_one_or_none()
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This invite link is invalid or has already been used.")
    return g


@router.get("/api/invites/{token}", response_model=InvitePreviewOut)
async def preview_invite(token: str, user: CurrentUser, db: DB) -> InvitePreviewOut:
    await ratelimit.check(db, (ratelimit.CLAIM_INVITE, user.id))
    g = await _by_invite(db, token, lock=False)
    return InvitePreviewOut(
        owner=person(g.owner),  # type: ignore[arg-type]
        label=g.label,
        status=effective_status(g),  # type: ignore[arg-type]
        budget_micro=g.budget_micro,
        duration_seconds=g.duration_seconds,
        ends_at=g.ends_at,
        providers=[link.provider for link in g.key_links],  # type: ignore[misc]
        allowed_models=list(g.allowed_models or []),
        rate_limit_per_min=g.rate_limit_per_min,
        invite_expires_at=g.invite_expires_at,
    )


@router.post("/api/invites/{token}/claim", response_model=GrantOut)
async def claim_invite(token: str, user: CurrentUser, db: DB) -> GrantOut:
    await ratelimit.check(db, (ratelimit.CLAIM_INVITE, user.id))
    g = await _by_invite(db, token, lock=True)
    if g.owner_id == user.id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "This is your own invite. Send the link to your guest.")
    st = effective_status(g)
    if st != "pending":
        raise HTTPException(status.HTTP_410_GONE, f"This invite is no longer valid ({st}).")
    t = now()
    if g.duration_seconds is not None:
        g.ends_at = t + timedelta(seconds=g.duration_seconds)  # the clock starts when claimed
    elif g.ends_at is None or g.ends_at <= t:
        raise HTTPException(status.HTTP_410_GONE, "This invite's end time has already passed.")
    g.guest_id, g.status, g.starts_at = user.id, "active", t
    g.invite_token_hash = None  # single use
    audit(db, user, "grant.invite_claimed", g)
    await db.commit()
    return await _reload_out(db, g, user)


# ---- owner controls --------------------------------------------------------------------


@router.post("/api/grants/{grant_id}/pause", response_model=GrantOut)
async def pause(grant_id: uuid.UUID, user: CurrentUser, db: DB) -> GrantOut:
    g = await _load(db, grant_id, user, owner_only=True, lock=True)
    if g.status != "active":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only an active grant can be paused.")
    g.status = "paused"
    audit(db, user, "grant.paused", g)
    await db.commit()
    return await _reload_out(db, g, user)


@router.post("/api/grants/{grant_id}/resume", response_model=GrantOut)
async def resume(grant_id: uuid.UUID, user: CurrentUser, db: DB) -> GrantOut:
    g = await _load(db, grant_id, user, owner_only=True, lock=True)
    if g.status != "paused":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a paused grant can be resumed.")
    g.status = "active"
    audit(db, user, "grant.resumed", g)
    await db.commit()
    return await _reload_out(db, g, user)


@router.post("/api/grants/{grant_id}/extend", response_model=GrantOut)
async def extend(grant_id: uuid.UUID, body: ExtendIn, user: CurrentUser, db: DB) -> GrantOut:
    g = await _load(db, grant_id, user, owner_only=True, lock=True)
    t = now()
    if g.status == "revoked":
        raise HTTPException(status.HTTP_409_CONFLICT, "A revoked grant can't be extended.")
    if g.status == "pending":
        # Not claimed yet: lengthen the duration (or move the fixed end).
        if g.duration_seconds is not None and body.add_minutes is not None:
            g.duration_seconds += body.add_minutes * 60
        else:
            new_end = body.ends_at or (max(g.ends_at or t, t) + timedelta(minutes=body.add_minutes or 0))
            g.ends_at, g.duration_seconds = new_end, None
    else:
        assert g.ends_at is not None
        new_end = body.ends_at or (max(g.ends_at, t) + timedelta(minutes=body.add_minutes or 0))
        g.ends_at = new_end
    if g.ends_at is not None and g.ends_at <= t:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The new end time must be in the future.")
    if g.ends_at is not None and (g.ends_at - t).total_seconds() > MAX_GRANT_SECONDS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Grants can last at most a year from now.")
    audit(db, user, "grant.extended", g, ends_at=g.ends_at.isoformat() if g.ends_at else None,
          duration_seconds=g.duration_seconds)
    await _rearm(db, g, ("time_80", "time_up"))
    await db.commit()
    return await _reload_out(db, g, user)


@router.post("/api/grants/{grant_id}/topup", response_model=GrantOut)
async def top_up(grant_id: uuid.UUID, body: TopUpIn, user: CurrentUser, db: DB) -> GrantOut:
    g = await _load(db, grant_id, user, owner_only=True, lock=True)
    if g.status == "revoked":
        raise HTTPException(status.HTTP_409_CONFLICT, "A revoked grant can't be topped up.")
    add = usd_to_micro(body.amount_usd)
    if g.budget_micro + add > MAX_BUDGET_MICRO:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "That would take the budget over $100,000.")
    g.budget_micro += add  # row is locked, so this can't race the gateway's settle
    audit(db, user, "grant.topped_up", g, added_micro=add, budget_micro=g.budget_micro)
    await _rearm(db, g, ("budget_80", "budget_used_up"))
    await db.commit()
    return await _reload_out(db, g, user)


@router.post("/api/grants/{grant_id}/revoke", response_model=GrantOut)
async def revoke(grant_id: uuid.UUID, user: CurrentUser, db: DB) -> GrantOut:
    g = await _load(db, grant_id, user, owner_only=True, lock=True)
    if g.status == "revoked":
        raise HTTPException(status.HTTP_409_CONFLICT, "This grant is already revoked.")
    t = now()
    g.status, g.revoked_at, g.invite_token_hash = "revoked", t, None
    for k in g.guest_keys:
        if k.revoked_at is None:
            k.revoked_at = t
    audit(db, user, "grant.revoked", g)
    await db.commit()
    return await _reload_out(db, g, user)


# ---- guest key ---------------------------------------------------------------------------


@router.post("/api/grants/{grant_id}/key", response_model=GuestKeyOut, status_code=status.HTTP_201_CREATED)
async def issue_guest_key(grant_id: uuid.UUID, user: CurrentUser, db: DB) -> GuestKeyOut:
    """Issue the guest's ShareBox key, shown once. Issuing again replaces (revokes) the old one.

    Only the guest can do this, so the owner never sees the guest key.
    """
    await ratelimit.check(db, (ratelimit.GUEST_KEY, user.id))
    q = (
        select(Grant)
        .where(Grant.id == grant_id, Grant.guest_id == user.id)
        .with_for_update(of=Grant)
        .execution_options(populate_existing=True)
    )
    g = (await db.execute(q)).scalar_one_or_none()
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Grant not found.")
    st = effective_status(g)
    if st not in ("active", "paused"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"This grant is {st}, so no key can be issued.")
    t = now()
    replaced = 0
    for k in g.guest_keys:
        if k.revoked_at is None and k.kind == "tool":  # web-chat keys are separate
            k.revoked_at = t
            replaced += 1
    key, key_hash, prefix = new_guest_key()
    db.add(GuestKey(grant_id=g.id, key_hash=key_hash, prefix=prefix, kind="tool"))
    audit(db, user, "guest_key.issued", g, replaced=replaced)
    await db.commit()
    base = get_settings().gateway_public_url.rstrip("/")
    return GuestKeyOut(key=key, prefix=prefix, anthropic_base_url=base, openai_base_url=f"{base}/v1")


@router.post("/api/grants/{grant_id}/web-key", response_model=WebKeyOut, status_code=status.HTTP_201_CREATED)
async def issue_web_key(grant_id: uuid.UUID, user: CurrentUser, db: DB) -> WebKeyOut:
    """A short-lived key for the web chat. The browser keeps it in memory only and sends it to the
    same gateway, so chat goes through the same checks, budget and usage records as any tool.
    Only the guest can get one, and only while the grant is active."""
    await ratelimit.check(db, (ratelimit.WEB_KEY, user.id))
    g = (
        await db.execute(
            select(Grant).where(Grant.id == grant_id, Grant.guest_id == user.id).execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Grant not found.")
    st = effective_status(g)
    if st != "active":
        raise HTTPException(status.HTTP_409_CONFLICT, f"This grant is {st}, so chat isn't available.")
    t = now()
    for k in g.guest_keys:  # tidy up web keys that have lapsed
        if k.kind == "web" and k.revoked_at is None and k.expires_at and k.expires_at <= t:
            k.revoked_at = t
    key, key_hash, prefix = new_guest_key()
    expires = t + timedelta(hours=get_settings().web_key_ttl_hours)
    db.add(GuestKey(grant_id=g.id, key_hash=key_hash, prefix=prefix, kind="web", expires_at=expires))
    await db.commit()
    return WebKeyOut(key=key, expires_at=expires)
