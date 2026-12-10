"""FastAPI dependencies for admin and client API-key authentication."""

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.clients import service
from app.clients.models import Client
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.security import verify_admin_api_key
from app.database import get_db


def require_admin_api_key(
    x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
) -> None:
    """Authenticate administrative requests using X-Admin-API-Key."""
    verify_admin_api_key(x_admin_api_key)


def get_current_client(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    db: Session = Depends(get_db),
) -> Client:
    """Authenticate a client request using the X-API-Key header."""
    if not x_api_key or not x_api_key.strip():
        raise UnauthorizedError(
            code="MISSING_API_KEY",
            message="X-API-Key header is required.",
        )

    client = service.get_client_by_api_key(db, x_api_key.strip())
    if client is None:
        raise UnauthorizedError(
            code="INVALID_API_KEY",
            message="Invalid API key.",
        )

    if not client.is_active:
        raise ForbiddenError(
            code="INACTIVE_CLIENT",
            message="Client account is inactive.",
        )

    return client
