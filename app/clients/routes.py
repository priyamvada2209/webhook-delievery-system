"""FastAPI routes for client provisioning."""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.clients import service
from app.clients.dependencies import require_admin_api_key
from app.clients.schemas import ClientCreate, ClientCreateResponse
from app.database import get_db

router = APIRouter(prefix="/api/v1/clients", tags=["Clients"])


@router.post(
    "",
    response_model=ClientCreateResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_admin_api_key)],
    summary="Provision a new API client",
)
def create_client_endpoint(
    payload: ClientCreate,
    db: Session = Depends(get_db),
) -> ClientCreateResponse:
    """Create a new client and return its one-time API key."""
    client, raw_api_key = service.create_client(db, payload)
    return ClientCreateResponse(
        id=client.id,
        name=client.name,
        api_key=raw_api_key,
    )
