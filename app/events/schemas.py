"""Pydantic schemas for event ingestion."""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.core.validators import validate_event_type


class EventCreate(BaseModel):
    """Request payload for submitting an event for webhook delivery."""

    event_type: str = Field(..., min_length=1, max_length=255)
    payload: dict[str, Any]

    @field_validator("event_type")
    @classmethod
    def validate_event_type_value(cls, value: str) -> str:
        """Validate event_type is a non-empty, non-whitespace string."""
        return validate_event_type(value)


class EventIngestResponse(BaseModel):
    """Response returned when an event is accepted for processing."""

    event_id: UUID
    event_type: str
    deliveries_created: int
    message: str = "Event accepted for processing"
