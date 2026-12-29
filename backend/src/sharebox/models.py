"""Database tables.

Milestone 1: users, sessions, provider keys, audit log.
Milestone 2: access requests, grants (+ which owner key serves each provider), guest keys.
Milestone 3: model prices, usage records, budget reservations, rate-limit counters.

Money is stored as integer micro-dollars (1 USD = 1_000_000), never floats.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from sharebox.db import Base

PROVIDERS = ("openai", "anthropic", "google")


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    # Public handle for the "request access" link (/request/<handle>). Email is never exposed.
    handle: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Session(Base):
    """Server-side sign-in session. Only a hash of the cookie token is stored."""

    __tablename__ = "sessions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ProviderKey(Base):
    """An owner's real provider API key, encrypted with the vault master key.

    status: active | deleted. On delete the ciphertext is wiped, the row kept for the audit trail.
    """

    __tablename__ = "provider_keys"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE")
    )
    provider: Mapped[str] = mapped_column(String(20))
    label: Mapped[str] = mapped_column(String(80))
    encrypted_key: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    last4: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(20), default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_provider_keys_owner_status", "owner_id", "status"),)


class AuditLog(Base):
    """Owner actions (key added/removed, later grant changes). Never holds secrets."""

    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    actor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    action: Mapped[str] = mapped_column(String(60))
    target_type: Mapped[str] = mapped_column(String(40))
    target_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AccessRequest(Base):
    """A guest asking an owner for a grant. status: pending | approved | declined | cancelled."""

    __tablename__ = "access_requests"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    guest_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    note: Mapped[str] = mapped_column(String(500), default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    grant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("grants.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    guest: Mapped[User] = relationship(foreign_keys=[guest_id], lazy="selectin")
    owner: Mapped[User] = relationship(foreign_keys=[owner_id], lazy="selectin")

    __table_args__ = (
        # At most one open request per guest/owner pair.
        Index(
            "uq_access_requests_pending_pair",
            "guest_id",
            "owner_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )


class Grant(Base):
    """Owner lets guest spend up to budget, until ends_at, at most N requests/min.

    Stored status: pending (invite not yet claimed) | active | paused | revoked.
    `expired` and `exhausted` are derived from ends_at and spent vs budget at read time
    (see sharebox.grants.effective_status), so they can never lag behind the clock.
    """

    __tablename__ = "grants"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    guest_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    label: Mapped[str] = mapped_column(String(80), default="")

    budget_micro: Mapped[int] = mapped_column(BigInteger)
    spent_micro: Mapped[int] = mapped_column(BigInteger, default=0)
    reserved_micro: Mapped[int] = mapped_column(BigInteger, default=0)

    # A pending invite may carry a duration that starts when it's claimed, or a fixed end time.
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)

    allowed_models: Mapped[list] = mapped_column(JSONB, default=list)  # empty = any model
    rate_limit_per_min: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))

    invite_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    invite_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    owner: Mapped[User] = relationship(foreign_keys=[owner_id], lazy="selectin")
    guest: Mapped[User | None] = relationship(foreign_keys=[guest_id], lazy="selectin")
    key_links: Mapped[list["GrantProviderKey"]] = relationship(
        lazy="selectin", cascade="all, delete-orphan", order_by="GrantProviderKey.provider"
    )
    guest_keys: Mapped[list["GuestKey"]] = relationship(lazy="selectin", cascade="all, delete-orphan")

    __table_args__ = (
        CheckConstraint("budget_micro > 0", name="ck_grants_budget_positive"),
        CheckConstraint("spent_micro >= 0", name="ck_grants_spent_nonneg"),
        CheckConstraint("reserved_micro >= 0", name="ck_grants_reserved_nonneg"),
        CheckConstraint(
            "status IN ('pending','active','paused','revoked')", name="ck_grants_status"
        ),
    )


class GrantProviderKey(Base):
    """Which of the owner's keys serves each provider for a grant (one per provider)."""

    __tablename__ = "grant_provider_keys"

    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("grants.id", ondelete="CASCADE"), primary_key=True
    )
    provider: Mapped[str] = mapped_column(String(20), primary_key=True)
    provider_key_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("provider_keys.id", ondelete="CASCADE")
    )

    provider_key: Mapped[ProviderKey] = relationship(lazy="selectin")


class GuestKey(Base):
    """A ShareBox key (sk-share-…) for one grant. Only its SHA-256 is stored; shown once."""

    __tablename__ = "guest_keys"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("grants.id", ondelete="CASCADE"), index=True
    )
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    prefix: Mapped[str] = mapped_column(String(24))
    # tool: the key the guest pastes into their tools (one at a time, no expiry).
    # web: a short-lived key the web chat holds in memory only; several may exist.
    kind: Mapped[str] = mapped_column(String(10), default="tool", server_default="tool")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ModelPrice(Base):
    """Price per million tokens, in micro-dollars (so $3.00/M is 3_000_000).

    cache_read / cache_write fall back to the input price when unset.
    A row for `claude-sonnet-4-5` also prices dated versions such as `claude-sonnet-4-5-20250929`.
    """

    __tablename__ = "model_prices"

    provider: Mapped[str] = mapped_column(String(20), primary_key=True)
    model: Mapped[str] = mapped_column(String(120), primary_key=True)
    input_per_m: Mapped[int] = mapped_column(BigInteger)
    output_per_m: Mapped[int] = mapped_column(BigInteger)
    cache_read_per_m: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cache_write_per_m: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # Some models cost more once a request's input passes a size (e.g. 200k tokens).
    # For cache entries kept longer (Anthropic 1h, OpenAI 12h)
    cache_write_long_per_m: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    long_threshold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    long_input_per_m: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    long_output_per_m: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class UsageRecord(Base):
    """One row per gateway request: numbers only, never prompt or response content.

    status: ok | provider_error | upstream_failed | stale (reservation expired, charged the estimate)
    """

    __tablename__ = "usage_records"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("grants.id", ondelete="CASCADE")
    )
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(120))
    endpoint: Mapped[str] = mapped_column(String(40))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)  # includes cached input
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_micro: Mapped[int] = mapped_column(BigInteger, default=0)
    estimate_micro: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(20))
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (Index("ix_usage_records_grant_created", "grant_id", "created_at"),)


class Reservation(Base):
    """Money held for one in-flight request. Settled (deleted) when the request ends;
    the cleanup job charges and deletes any that outlive `expires_at` (crashed requests)."""

    __tablename__ = "reservations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("grants.id", ondelete="CASCADE"), index=True
    )
    amount_micro: Mapped[int] = mapped_column(BigInteger)
    provider: Mapped[str] = mapped_column(String(20))
    model: Mapped[str] = mapped_column(String(120))
    endpoint: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Notification(Base):
    """An alert for one user about one grant (budget 80% / used up, time 80% / up, revoked).

    Created when the user next loads their alerts, from the grant's current numbers, so no
    background job is needed. One per (user, grant, kind); extend and top-up clear the matching
    ones so they can fire again.
    """

    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=_uuid)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE")
    )
    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("grants.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("uq_notifications_user_grant_kind", "user_id", "grant_id", "kind", unique=True),
        Index("ix_notifications_user_created", "user_id", "created_at"),
    )


class RateCounter(Base):
    """Requests per grant in one fixed one-minute window."""

    __tablename__ = "rate_counters"

    grant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("grants.id", ondelete="CASCADE"), primary_key=True
    )
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)


class AttemptCounter(Base):
    """Attempts at a sensitive App API action in one fixed window. `key` is a hash of the action
    and the email, IP address or user it counts for."""

    __tablename__ = "attempt_counters"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    count: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
