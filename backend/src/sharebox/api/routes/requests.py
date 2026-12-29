"""Access requests: a guest asks an owner; the owner approves (creating a grant) or declines."""

import uuid
from datetime import timedelta

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from sharebox.api.deps import DB, CurrentUser
from sharebox.api.schemas import GrantOut, GrantTerms, PersonOut, RequestIn, RequestOut
from sharebox.core import ratelimit
from sharebox.grants import audit, grant_out, now, owner_key_links, reload, resolve_end, usd_to_micro
from sharebox.models import AccessRequest, AuditLog, Grant, User

router = APIRouter(tags=["requests"])


@router.get("/api/users/{handle}", response_model=PersonOut)
async def find_user(handle: str, me: CurrentUser, db: DB) -> User:
    """Look up an owner by their public handle (for the request-access page)."""
    await ratelimit.check(db, (ratelimit.FIND_USER, me.id))
    user = (
        await db.execute(select(User).where(User.handle == handle.strip().lower()))
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No one with that handle.")
    return user


@router.post("/api/requests", response_model=RequestOut, status_code=status.HTTP_201_CREATED)
async def create_request(body: RequestIn, user: CurrentUser, db: DB) -> AccessRequest:
    await ratelimit.check(db, (ratelimit.ACCESS_REQUEST, user.id))
    owner = (
        await db.execute(select(User).where(User.handle == body.owner_handle.strip().lower()))
    ).scalar_one_or_none()
    if owner is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No one with that handle.")
    if owner.id == user.id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "You can't request access from yourself.")
    req = AccessRequest(guest_id=user.id, owner_id=owner.id, note=body.note.strip(), status="pending")
    db.add(req)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "You already have a pending request with this person.")
    await db.refresh(req, ["guest", "owner"])
    return req


@router.get("/api/requests/incoming", response_model=list[RequestOut])
async def incoming(user: CurrentUser, db: DB) -> list[AccessRequest]:
    rows = await db.execute(
        select(AccessRequest)
        .where(AccessRequest.owner_id == user.id)
        .order_by(AccessRequest.created_at.desc())
        .limit(100)
    )
    return list(rows.scalars())


@router.get("/api/requests/outgoing", response_model=list[RequestOut])
async def outgoing(user: CurrentUser, db: DB) -> list[AccessRequest]:
    rows = await db.execute(
        select(AccessRequest)
        .where(AccessRequest.guest_id == user.id)
        .order_by(AccessRequest.created_at.desc())
        .limit(100)
    )
    return list(rows.scalars())


async def _pending(db: DB, req_id: uuid.UUID, *, owner: User | None = None, guest: User | None = None):
    q = select(AccessRequest).where(AccessRequest.id == req_id).with_for_update()
    q = q.where(AccessRequest.owner_id == owner.id) if owner else q.where(AccessRequest.guest_id == guest.id)  # type: ignore[union-attr]
    req = (await db.execute(q)).scalar_one_or_none()
    if req is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Request not found.")
    if req.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, f"This request was already {req.status}.")
    return req


@router.post("/api/requests/{req_id}/approve", response_model=GrantOut, status_code=status.HTTP_201_CREATED)
async def approve(req_id: uuid.UUID, terms: GrantTerms, user: CurrentUser, db: DB) -> GrantOut:
    req = await _pending(db, req_id, owner=user)
    links = await owner_key_links(db, user, terms.provider_key_ids)
    start = now()
    ends_at, duration = resolve_end(terms, start)
    grant = Grant(
        owner_id=user.id,
        guest_id=req.guest_id,
        budget_micro=usd_to_micro(terms.budget_usd),
        spent_micro=0,
        reserved_micro=0,
        starts_at=start,
        ends_at=ends_at or start + timedelta(seconds=duration or 0),
        duration_seconds=duration,
        allowed_models=terms.allowed_models,
        rate_limit_per_min=terms.rate_limit_per_min,
        status="active",
        key_links=links,
    )
    db.add(grant)
    await db.flush()
    req.status, req.grant_id, req.decided_at = "approved", grant.id, start
    audit(db, user, "grant.created_from_request", grant, request_id=str(req.id),
          budget_micro=grant.budget_micro, providers=[link.provider for link in links])
    await db.commit()
    return grant_out(await reload(db, grant.id), user)


@router.post("/api/requests/{req_id}/decline", response_model=RequestOut)
async def decline(req_id: uuid.UUID, user: CurrentUser, db: DB) -> AccessRequest:
    req = await _pending(db, req_id, owner=user)
    req.status, req.decided_at = "declined", now()
    db.add(AuditLog(actor_id=user.id, action="request.declined", target_type="access_request",
                    target_id=req.id, details={}))
    await db.commit()
    return req


@router.post("/api/requests/{req_id}/cancel", response_model=RequestOut)
async def cancel(req_id: uuid.UUID, user: CurrentUser, db: DB) -> AccessRequest:
    req = await _pending(db, req_id, guest=user)
    req.status, req.decided_at = "cancelled", now()
    await db.commit()
    return req
