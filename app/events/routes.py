"""FastAPI routes for webhook event ingestion."""

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.clients.dependencies import get_current_client
from app.clients.models import Client
from app.database import get_db
from app.events import service
from app.events.schemas import EventCreate, EventIngestResponse

router = APIRouter(prefix="/api/v1/events", tags=["Events"])


@router.post(
    "",
    response_model=EventIngestResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest a webhook event",
)
def ingest_event_endpoint(
    payload: EventCreate,
    current_client: Client = Depends(get_current_client),
    db: Session = Depends(get_db),
) -> EventIngestResponse:
    """Accept an event for the authenticated client and enqueue pending deliveries."""
    event, deliveries_created = service.ingest_event(db, current_client.id, payload)
    return EventIngestResponse(
        event_id=event.id,
        event_type=event.event_type,
        deliveries_created=deliveries_created,
    )
