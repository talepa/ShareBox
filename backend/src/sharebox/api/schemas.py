"""Request and response bodies for the App API."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)

Provider = Literal["openai", "anthropic", "google"]
GrantStatus = Literal["pending", "active", "paused", "expired", "exhausted", "revoked"]


class SignupIn(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=120)
    password: SecretStr = Field(min_length=10, max_length=200)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Name can't be blank.")
        return v


class LoginIn(BaseModel):
    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=200)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    email: str
    name: str
    handle: str


class CsrfOut(BaseModel):
    csrf_token: str


class KeyIn(BaseModel):
    provider: Provider
    label: str = Field(min_length=1, max_length=80)
    api_key: SecretStr = Field(min_length=1, max_length=1024)

    @field_validator("label")
    @classmethod
    def _strip_label(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Label can't be blank.")
        return v


class KeyOut(BaseModel):
    """What the owner sees about a saved key. Never the key itself."""

    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    provider: Provider
    label: str
    last4: str
    status: str
    created_at: datetime


# ---- Milestone 2: people, grants, requests, invites -------------------------------------


class PersonOut(BaseModel):
    """Another user, as shown to you. Never includes their email."""

    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    handle: str


class GrantTerms(BaseModel):
    """What an owner sets when approving a request or creating an invite."""

    budget_usd: Decimal = Field(gt=0, le=10_000, max_digits=8, decimal_places=2)
    duration_minutes: int | None = Field(default=None, ge=5, le=60 * 24 * 365)
    ends_at: AwareDatetime | None = None
    provider_key_ids: list[uuid.UUID] = Field(min_length=1, max_length=3)
    allowed_models: list[str] = Field(default_factory=list, max_length=50)
    rate_limit_per_min: int = Field(default=30, ge=1, le=600)

    @model_validator(mode="after")
    def _one_end(self):
        if (self.duration_minutes is None) == (self.ends_at is None):
            raise ValueError("Give either a duration or an end time.")
        return self

    @field_validator("allowed_models")
    @classmethod
    def _clean_models(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for m in v:
            m = m.strip()
            if not m:
                continue
            if len(m) > 100 or any(c.isspace() for c in m):
                raise ValueError("Model names can't contain spaces and must be under 100 characters.")
            if m not in out:
                out.append(m)
        return out


class CreateGrantIn(GrantTerms):
    label: str = Field(default="", max_length=80)


class KeyRef(BaseModel):
    """Which owner key serves a provider (owner view only)."""

    provider: Provider
    label: str
    last4: str
    deleted: bool


class GrantOut(BaseModel):
    id: uuid.UUID
    role: Literal["owner", "guest"]
    label: str
    status: GrantStatus
    owner: PersonOut
    guest: PersonOut | None
    budget_micro: int
    spent_micro: int
    reserved_micro: int
    remaining_micro: int
    starts_at: datetime | None
    ends_at: datetime | None
    duration_seconds: int | None
    providers: list[Provider]
    keys: list[KeyRef] | None
    allowed_models: list[str]
    rate_limit_per_min: int
    guest_key_prefix: str | None
    invite_expires_at: datetime | None
    created_at: datetime


class InviteCreatedOut(BaseModel):
    """Returned once, when the owner creates an invite. The token is not stored."""

    grant: GrantOut
    invite_token: str


class InvitePreviewOut(BaseModel):
    owner: PersonOut
    label: str
    status: GrantStatus
    budget_micro: int
    duration_seconds: int | None
    ends_at: datetime | None
    providers: list[Provider]
    allowed_models: list[str]
    rate_limit_per_min: int
    invite_expires_at: datetime | None


class GuestKeyOut(BaseModel):
    """Returned once, to the guest only."""

    key: str
    prefix: str
    anthropic_base_url: str
    openai_base_url: str


class WebKeyOut(BaseModel):
    """A short-lived key for the web chat, held in the browser's memory only."""

    key: str
    expires_at: datetime


class ExtendIn(BaseModel):
    add_minutes: int | None = Field(default=None, ge=1, le=60 * 24 * 365)
    ends_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def _one(self):
        if (self.add_minutes is None) == (self.ends_at is None):
            raise ValueError("Give either minutes to add or a new end time.")
        return self


class TopUpIn(BaseModel):
    amount_usd: Decimal = Field(gt=0, le=10_000, max_digits=8, decimal_places=2)


class RequestIn(BaseModel):
    owner_handle: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)


class RequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    status: Literal["pending", "approved", "declined", "cancelled"]
    note: str
    guest: PersonOut
    owner: PersonOut
    grant_id: uuid.UUID | None
    created_at: datetime
    decided_at: datetime | None
