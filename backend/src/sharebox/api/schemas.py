"""Request and response bodies for the App API."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator

Provider = Literal["openai", "anthropic", "google"]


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
