"""Client request and response DTOs for the live client setup flow."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ClientCreate(BaseModel):
    """Client finance-contact details; contacts remain optional and are never inferred."""

    model_config = ConfigDict(str_strip_whitespace=True)

    display_name: str = Field(min_length=1, max_length=200)
    contact_name: str | None = Field(default=None, max_length=200)
    contact_whatsapp: str | None = Field(default=None, max_length=40)
    contact_email: str | None = Field(default=None, max_length=254)

    @field_validator("display_name", mode="before")
    @classmethod
    def normalize_display_name(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("contact_name", "contact_whatsapp", "contact_email")
    @classmethod
    def normalize_optional_contacts(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class ClientRead(BaseModel):
    """Stable client DTO consumed by the frontend client selector and report flow."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    display_name: str
    contact_name: str | None = None
    contact_whatsapp: str | None = None
    contact_email: str | None = None
