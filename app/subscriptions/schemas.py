"""Pydantic schemas for webhook subscription requests and responses."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from app.core.security import validate_webhook_url


def _validate_event_types_list(value: list[str]) -> list[str]:
    """Validate that event_types is non-empty, has no blank items, and has no duplicates."""
    if not value:
        raise ValueError("event_types must contain at least one event type.")

    normalized: list[str] = []
    seen: set[str] = set()
    for raw_item in value:
        stripped = raw_item.strip()
        if not stripped:
            raise ValueError("event_types items must be non-empty and cannot be whitespace-only.")
        if stripped in seen:
            raise ValueError(f"Duplicate event type '{stripped}' is not allowed.")
        seen.add(stripped)
        normalized.append(stripped)
    return normalized


class SubscriptionCreate(BaseModel):
    """Request payload to register a new webhook subscription."""

    url: HttpUrl
    event_types: list[str] = Field(..., min_length=1)

    @field_validator("url", mode="after")
    @classmethod
    def validate_url_ssrf(cls, value: HttpUrl) -> HttpUrl:
        """Ensure the webhook URL does not target private or internal destinations."""
        validate_webhook_url(str(value))
        return value

    @field_validator("event_types")
    @classmethod
    def validate_event_types(cls, value: list[str]) -> list[str]:
        """Validate event_types structure on creation."""
        return _validate_event_types_list(value)


class SubscriptionUpdate(BaseModel):
    """Request payload for partial updates to an existing subscription."""

    url: HttpUrl | None = None
    event_types: list[str] | None = Field(default=None, min_length=1)
    is_active: bool | None = None

    @field_validator("url", mode="after")
    @classmethod
    def validate_url_ssrf(cls, value: HttpUrl | None) -> HttpUrl | None:
        """Ensure an updated webhook URL does not target private or internal destinations."""
        if value is not None:
            validate_webhook_url(str(value))
        return value

    @field_validator("event_types")
    @classmethod
    def validate_event_types(cls, value: list[str] | None) -> list[str] | None:
        """Validate event_types structure when provided on update."""
        if value is None:
            return None
        return _validate_event_types_list(value)

    @model_validator(mode="after")
    def validate_non_null_provided_fields(self) -> "SubscriptionUpdate":
        """Reject explicit null values for non-nullable subscription fields."""
        for field_name in ("url", "event_types", "is_active"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"'{field_name}' cannot be null when provided.")
        return self


class SubscriptionRead(BaseModel):
    """Public representation of a subscription (excludes the secret)."""

    id: UUID
    url: str
    event_types: list[str]
    is_active: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SubscriptionCreateResponse(SubscriptionRead):
    """Response returned once upon creation, including the generated plaintext secret."""

    secret: str
