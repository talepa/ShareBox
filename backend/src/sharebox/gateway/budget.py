"""Budget safety in Postgres: rate limit -> reserve -> settle, plus stale-reservation cleanup.

The reserve is one conditional UPDATE. Postgres locks the grant row while it runs, so concurrent
requests are serialised on it: the condition `spent + reserved + estimate <= budget` is always
checked against the latest numbers, and the budget can't be overspent however many requests
arrive at once.
"""

import math
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from sharebox.models import Grant, RateCounter, Reservation, UsageRecord


async def hit_rate_limit(db: AsyncSession, grant_id: uuid.UUID, limit: int) -> int | None:
    """Count this request in the current minute. Returns seconds to wait if over the limit."""
    now = datetime.now(UTC)
    window = now.replace(second=0, microsecond=0)
    stmt = (
        insert(RateCounter)
        .values(grant_id=grant_id, window_start=window, count=1)
        .on_conflict_do_update(
            index_elements=["grant_id", "window_start"], set_={"count": RateCounter.count + 1}
        )
        .returning(RateCounter.count)
    )
    count = (await db.execute(stmt)).scalar_one()
    await db.commit()
    if count > limit:
        return max(1, math.ceil(60 - (now - window).total_seconds()))
    return None


async def reserve(
    db: AsyncSession,
    grant_id: uuid.UUID,
    amount: int,
    *,
    provider: str,
    model: str,
    endpoint: str,
    ttl_seconds: float,
) -> uuid.UUID | None:
    """Hold `amount` micro-dollars for one request, or return None if the grant can't cover it
    (or is no longer active, or its time is up)."""
    stmt = (
        update(Grant)
        .where(
            Grant.id == grant_id,
            Grant.status == "active",
            Grant.ends_at > func.now(),
            (Grant.starts_at.is_(None)) | (Grant.starts_at <= func.now()),
            Grant.spent_micro + Grant.reserved_micro + amount <= Grant.budget_micro,
        )
        .values(reserved_micro=Grant.reserved_micro + amount)
        .returning(Grant.id)
        .execution_options(synchronize_session=False)
    )
    if (await db.execute(stmt)).scalar_one_or_none() is None:
        await db.rollback()
        return None
    rid = uuid.uuid4()
    db.add(
        Reservation(
            id=rid,
            grant_id=grant_id,
            amount_micro=amount,
            provider=provider,
            model=model,
            endpoint=endpoint,
            expires_at=datetime.now(UTC) + timedelta(seconds=ttl_seconds),
        )
    )
    await db.commit()
    return rid


async def settle(db: AsyncSession, reservation_id: uuid.UUID, cost: int, record: dict) -> None:
    """Release the hold, charge the real cost, and write the usage record, in one transaction."""
    held = (
        await db.execute(
            delete(Reservation).where(Reservation.id == reservation_id).returning(
                Reservation.grant_id, Reservation.amount_micro
            )
        )
    ).one_or_none()
    if held is not None:
        grant_id, amount = held
        await db.execute(
            update(Grant)
            .where(Grant.id == grant_id)
            .values(reserved_micro=Grant.reserved_micro - amount, spent_micro=Grant.spent_micro + cost)
            .execution_options(synchronize_session=False)
        )
    else:
        # The cleanup job already settled this reservation at its estimate; don't charge twice.
        cost = 0
    db.add(UsageRecord(cost_micro=cost, **record))
    await db.commit()


async def cleanup(db: AsyncSession) -> int:
    """Charge and release reservations whose request never settled (e.g. a crashed worker).
    No usage is known for them, so the estimate is charged. Also drops old rate counters."""
    rows = (
        await db.execute(
            delete(Reservation)
            .where(Reservation.expires_at < func.now())
            .returning(
                Reservation.grant_id,
                Reservation.amount_micro,
                Reservation.provider,
                Reservation.model,
                Reservation.endpoint,
            )
        )
    ).all()
    for grant_id, amount, provider, model, endpoint in rows:
        await db.execute(
            update(Grant)
            .where(Grant.id == grant_id)
            .values(reserved_micro=Grant.reserved_micro - amount, spent_micro=Grant.spent_micro + amount)
            .execution_options(synchronize_session=False)
        )
        db.add(
            UsageRecord(
                grant_id=grant_id,
                provider=provider,
                model=model,
                endpoint=endpoint,
                cost_micro=amount,
                estimate_micro=amount,
                status="stale",
            )
        )
    await db.execute(
        delete(RateCounter).where(RateCounter.window_start < func.now() - timedelta(minutes=5))
    )
    await db.commit()
    return len(rows)
