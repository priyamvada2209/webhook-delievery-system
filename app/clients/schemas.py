"""Pydantic schemas for client provisioning."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ClientCreate(BaseModel):
    """Request payload to provision a new API client."""

    name: str = Field(..., min_length=1, max_length=255)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Ensure client name is non-empty after stripping whitespace."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Client name cannot be empty or whitespace-only.")
        return stripped


class ClientCreateResponse(BaseModel):
    """Response returned once upon client creation, including the plaintext API key."""

    id: UUID
    name: str
    api_key: str
    message: str = "Save this API key. It will not be shown again."


class ClientRead(BaseModel):
    """Public client representation without API key material."""

    id: UUID
    name: str
    is_active: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
