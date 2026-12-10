"""Business logic for atomic event ingestion and pending delivery creation."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.deliveries.models import Delivery, DeliveryStatus
from app.events.models import Event
from app.events.schemas import EventCreate
from app.subscriptions.models import Subscription

logger = get_logger(__name__)


def ingest_event(
    db: Session,
    client_id: UUID,
    payload: EventCreate,
) -> tuple[Event, int]:
    """Persist an Event and create pending Delivery records in one transaction.

    Matches only active subscriptions belonging to ``client_id`` whose JSONB
    ``event_types`` array contains ``payload.event_type``.
    """
    event = Event(
        client_id=client_id,
        event_type=payload.event_type,
        payload=payload.payload,
    )
    try:
        db.add(event)
        db.flush()

        stmt = select(Subscription.id).where(
            Subscription.client_id == client_id,
            Subscription.is_active.is_(True),
            Subscription.event_types.contains([payload.event_type]),
        )
        matching_subscription_ids = list(db.scalars(stmt).all())

        deliveries = [
            Delivery(
                event_id=event.id,
                subscription_id=subscription_id,
                status=DeliveryStatus.PENDING.value,
                attempts=0,
            )
            for subscription_id in matching_subscription_ids
        ]
        if deliveries:
            db.add_all(deliveries)

        db.commit()
        db.refresh(event)
    except Exception:
        db.rollback()
        raise

    logger.info(
        "Ingested event id=%s client_id=%s event_type=%s deliveries_created=%d",
        event.id,
        client_id,
        event.event_type,
        len(deliveries),
    )
    return event, len(deliveries)
