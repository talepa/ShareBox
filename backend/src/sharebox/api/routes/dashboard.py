"""Dashboards: per-grant usage, alerts, and the public settings the UI needs.

Usage is numbers only (tokens, cost, model, time, status); there is no content to show.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from sharebox.api.deps import DB, CurrentUser
from sharebox.config import get_settings
from sharebox.grants import effective_status, now
from sharebox.models import Grant, Notification, UsageRecord

router = APIRouter(tags=["dashboard"])

RECENT_LIMIT = 50


class MetaOut(BaseModel):
    gateway_url: str
    openai_base_url: str


class UsageRow(BaseModel):
    created_at: datetime
    provider: str
    model: str
    endpoint: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cost_micro: int
    status: str
    latency_ms: int | None


class ModelTotal(BaseModel):
    model: str
    requests: int
    input_tokens: int
    output_tokens: int
    cost_micro: int


class UsageOut(BaseModel):
    requests: int
    input_tokens: int
    output_tokens: int
    cost_micro: int
    last_request_at: datetime | None
    by_model: list[ModelTotal]
    recent: list[UsageRow]


class NotificationOut(BaseModel):
    id: uuid.UUID
    grant_id: uuid.UUID
    kind: str
    role: str
    title: str
    text: str
    created_at: datetime
    read: bool


class NotificationsOut(BaseModel):
    unread: int
    items: list[NotificationOut]


@router.get("/api/meta", response_model=MetaOut)
async def meta() -> MetaOut:
    base = get_settings().gateway_public_url.rstrip("/")
    return MetaOut(gateway_url=base, openai_base_url=f"{base}/v1")


@router.get("/api/grants/{grant_id}/usage", response_model=UsageOut)
async def grant_usage(grant_id: uuid.UUID, user: CurrentUser, db: DB) -> UsageOut:
    """Usage of one grant, for its owner or its guest."""
    g = (
        await db.execute(
            select(Grant.id).where(Grant.id == grant_id, or_(Grant.owner_id == user.id, Grant.guest_id == user.id))
        )
    ).scalar_one_or_none()
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Grant not found.")
    U = UsageRecord
    totals = (
        await db.execute(
            select(func.count(), func.coalesce(func.sum(U.input_tokens), 0), func.coalesce(func.sum(U.output_tokens), 0),
                   func.coalesce(func.sum(U.cost_micro), 0), func.max(U.created_at)).where(U.grant_id == grant_id)
        )
    ).one()
    by_model = (
        await db.execute(
            select(U.model, func.count(), func.sum(U.input_tokens), func.sum(U.output_tokens), func.sum(U.cost_micro))
            .where(U.grant_id == grant_id)
            .group_by(U.model)
            .order_by(func.sum(U.cost_micro).desc())
        )
    ).all()
    recent = (
        await db.execute(select(U).where(U.grant_id == grant_id).order_by(U.created_at.desc()).limit(RECENT_LIMIT))
    ).scalars()
    return UsageOut(
        requests=totals[0], input_tokens=totals[1], output_tokens=totals[2], cost_micro=totals[3],
        last_request_at=totals[4],
        by_model=[ModelTotal(model=m, requests=n, input_tokens=i, output_tokens=o, cost_micro=c) for m, n, i, o, c in by_model],
        recent=[UsageRow.model_validate(r, from_attributes=True) for r in recent],
    )


# ---- alerts ----------------------------------------------------------------------------

BUDGET_KINDS = ("budget_80", "budget_used_up")
TIME_KINDS = ("time_80", "time_up")


def due_kinds(g: Grant, role: str, at: datetime) -> list[str]:
    """Which alerts this grant has earned right now, for the owner or the guest."""
    st = effective_status(g, at)
    if st == "pending":
        return []
    if st == "revoked":
        return ["revoked"] if role == "guest" else []
    kinds = []
    if g.spent_micro >= g.budget_micro:
        kinds.append("budget_used_up")
    elif g.spent_micro >= g.budget_micro * 0.8:
        kinds.append("budget_80")
    if g.ends_at and g.starts_at:
        if at >= g.ends_at:
            kinds.append("time_up")
        elif (at - g.starts_at) >= (g.ends_at - g.starts_at) * 0.8:
            kinds.append("time_80")
    return kinds


def _wording(kind: str, role: str, g: Grant) -> tuple[str, str]:
    if role == "owner":
        who = g.guest.name if g.guest else "Your guest"
        return {
            "budget_80": (f"{who} has used 80% of the budget", "Top up or let it run out."),
            "budget_used_up": (f"{who} has used the whole budget", "Their key stops working until you top up."),
            "time_80": (f"{who}'s access is almost over", "80% of the time has passed. Extend it if they need more."),
            "time_up": (f"{who}'s access has ended", "The time is up. Extend it to give more time."),
        }[kind]
    owner = g.owner.name
    return {
        "budget_80": ("80% of your budget is used", f"Ask {owner} for a top-up if you need more."),
        "budget_used_up": ("Your budget is used up", f"Requests are refused until {owner} tops it up."),
        "time_80": ("Your access is almost over", f"80% of the time has passed. {owner} can extend it."),
        "time_up": ("Your access has ended", f"The time is up. {owner} can extend it."),
        "revoked": ("Your access was revoked", f"{owner} ended this grant."),
    }[kind]


@router.get("/api/notifications", response_model=NotificationsOut)
async def notifications(user: CurrentUser, db: DB) -> NotificationsOut:
    at = now()
    grants = list(
        (await db.execute(select(Grant).where(or_(Grant.owner_id == user.id, Grant.guest_id == user.id)))).scalars()
    )
    by_id = {g.id: g for g in grants}
    roles = {g.id: ("owner" if g.owner_id == user.id else "guest") for g in grants}
    new = [
        {"user_id": user.id, "grant_id": g.id, "kind": k}
        for g in grants
        for k in due_kinds(g, roles[g.id], at)
    ]
    if new:
        await db.execute(insert(Notification).values(new).on_conflict_do_nothing())
        await db.commit()
    rows = list(
        (
            await db.execute(
                select(Notification).where(Notification.user_id == user.id).order_by(Notification.created_at.desc()).limit(30)
            )
        ).scalars()
    )
    items = []
    for n in rows:
        g = by_id.get(n.grant_id)
        if g is None:
            continue
        title, text = _wording(n.kind, roles[g.id], g)
        items.append(NotificationOut(id=n.id, grant_id=n.grant_id, kind=n.kind, role=roles[g.id], title=title,
                                     text=text, created_at=n.created_at, read=n.read_at is not None))
    unread = (
        await db.execute(
            select(func.count()).select_from(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None))
        )
    ).scalar_one()
    return NotificationsOut(unread=unread, items=items)


@router.post("/api/notifications/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_read(user: CurrentUser, db: DB) -> None:
    await db.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=now())
    )
    await db.commit()
