"""Owner provider keys: list, add (validate + encrypt), delete.

The plaintext key exists only inside `add_key`, for the length of the request.
It is never returned, logged, or put in an error message.
"""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from sharebox.api.deps import DB, CurrentUser
from sharebox.api.schemas import KeyIn, KeyOut
from sharebox.core import ratelimit, vault
from sharebox.models import AuditLog, ProviderKey
from sharebox.providers.validate import LiveResult, check_format, validate_live

router = APIRouter(prefix="/api/keys", tags=["keys"])

PROVIDER_NAMES = {"openai": "OpenAI", "anthropic": "Anthropic", "google": "Google"}


@router.get("", response_model=list[KeyOut])
async def list_keys(user: CurrentUser, db: DB) -> list[ProviderKey]:
    rows = await db.execute(
        select(ProviderKey)
        .where(ProviderKey.owner_id == user.id, ProviderKey.status == "active")
        .order_by(ProviderKey.created_at.desc())
    )
    return list(rows.scalars())


@router.post("", response_model=KeyOut, status_code=status.HTTP_201_CREATED)
async def add_key(body: KeyIn, user: CurrentUser, db: DB) -> ProviderKey:
    # Also stops ShareBox being used to test piles of stolen keys.
    await ratelimit.check(db, (ratelimit.ADD_KEY, user.id))
    secret = body.api_key.get_secret_value().strip()

    problem = check_format(body.provider, secret)
    if problem:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)

    result = await validate_live(body.provider, secret)
    name = PROVIDER_NAMES[body.provider]
    if result is LiveResult.INVALID:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"{name} rejected this key. Check that it's active and copied in full.",
        )
    if result is LiveResult.UNREACHABLE:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Couldn't reach {name} to check the key. Try again in a moment.",
        )

    key_id = uuid.uuid4()
    row = ProviderKey(
        id=key_id,
        owner_id=user.id,
        provider=body.provider,
        label=body.label,
        encrypted_key=vault.encrypt(secret, key_id),
        last4=secret[-4:],
        status="active",
    )
    del secret
    db.add(row)
    db.add(
        AuditLog(
            actor_id=user.id,
            action="provider_key.added",
            target_type="provider_key",
            target_id=key_id,
            details={"provider": body.provider, "label": body.label},
        )
    )
    await db.commit()
    await db.refresh(row)
    return row


@router.delete("/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_key(key_id: uuid.UUID, user: CurrentUser, db: DB) -> None:
    row = (
        await db.execute(
            select(ProviderKey).where(
                ProviderKey.id == key_id,
                ProviderKey.owner_id == user.id,  # ownership check: others get 404
                ProviderKey.status == "active",
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Key not found.")
    row.status = "deleted"
    row.encrypted_key = None  # crypto-shred: the ciphertext is gone for good
    row.deleted_at = datetime.now(UTC)
    db.add(
        AuditLog(
            actor_id=user.id,
            action="provider_key.deleted",
            target_type="provider_key",
            target_id=row.id,
            details={"provider": row.provider, "label": row.label},
        )
    )
    await db.commit()
