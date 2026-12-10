"""Pydantic schemas for webhook subscription requests and responses."""

import re
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

EVENT_TYPE_PATTERN = re.compile(r"^[a-zA-Z0-9]+([._-][a-zA-Z0-9]+)*$")


def _validate_event_types_list(value: list[str]) -> list[str]:
    """Validate and deduplicate a non-empty list of event type identifiers."""
    if not value:
        raise ValueError("event_types must contain at least one event type.")

    normalized: list[str] = []
    seen: set[str] = set()
    for raw_item in value:
        item = raw_item.strip()
        if not item or not EVENT_TYPE_PATTERN.match(item):
            raise ValueError(
                f"Invalid event type '{raw_item}'. Use alphanumeric segments separated by '.', '_', or '-'."
            )
        if item not in seen:
            seen.add(item)
            normalized.append(item)
    return normalized


class SubscriptionCreate(BaseModel):
    """Request payload to register a new webhook subscription."""

    url: HttpUrl
    event_types: list[str] = Field(..., min_length=1)

    @field_validator("event_types")
    @classmethod
    def validate_event_types(cls, value: list[str]) -> list[str]:
        """Validate event_types format and non-emptiness."""
        return _validate_event_types_list(value)


class SubscriptionUpdate(BaseModel):
    """Request payload for partial updates to an existing subscription."""

    url: HttpUrl | None = None
    event_types: list[str] | None = Field(default=None, min_length=1)
    is_active: bool | None = None

    @field_validator("event_types")
    @classmethod
    def validate_event_types(cls, value: list[str] | None) -> list[str] | None:
        """Validate event_types format when provided."""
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
    """Response returned once upon creation, including the generated secret."""

    secret: str
