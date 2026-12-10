"""FastAPI routes for client-scoped webhook subscription management."""

from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.clients.dependencies import get_current_client
from app.clients.models import Client
from app.database import get_db
from app.subscriptions import service
from app.subscriptions.schemas import (
    SubscriptionCreate,
    SubscriptionCreateResponse,
    SubscriptionRead,
    SubscriptionUpdate,
)

router = APIRouter(prefix="/api/v1/subscriptions", tags=["Subscriptions"])


@router.post(
    "",
    response_model=SubscriptionCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a webhook subscription",
)
def create_subscription_endpoint(
    payload: SubscriptionCreate,
    current_client: Client = Depends(get_current_client),
    db: Session = Depends(get_db),
) -> SubscriptionCreateResponse:
    """Register a new webhook endpoint for the authenticated client."""
    subscription, raw_secret = service.create_subscription(db, current_client.id, payload)
    return SubscriptionCreateResponse(
        id=subscription.id,
        url=subscription.url,
        event_types=subscription.event_types,
        is_active=subscription.is_active,
        created_at=subscription.created_at,
        updated_at=subscription.updated_at,
        secret=raw_secret,
    )


@router.get(
    "",
    response_model=list[SubscriptionRead],
    status_code=status.HTTP_200_OK,
    summary="List client webhook subscriptions",
)
def list_subscriptions_endpoint(
    current_client: Client = Depends(get_current_client),
    db: Session = Depends(get_db),
) -> list[SubscriptionRead]:
    """Return all webhook subscriptions owned by the authenticated client."""
    subscriptions = service.list_subscriptions(db, current_client.id)
    return [SubscriptionRead.model_validate(item) for item in subscriptions]


@router.get(
    "/{subscription_id}",
    response_model=SubscriptionRead,
    status_code=status.HTTP_200_OK,
    summary="Get a webhook subscription",
)
def get_subscription_endpoint(
    subscription_id: UUID,
    current_client: Client = Depends(get_current_client),
    db: Session = Depends(get_db),
) -> SubscriptionRead:
    """Retrieve a single webhook subscription owned by the authenticated client."""
    subscription = service.get_subscription(db, current_client.id, subscription_id)
    return SubscriptionRead.model_validate(subscription)


@router.patch(
    "/{subscription_id}",
    response_model=SubscriptionRead,
    status_code=status.HTTP_200_OK,
    summary="Update a webhook subscription",
)
def update_subscription_endpoint(
    subscription_id: UUID,
    payload: SubscriptionUpdate,
    current_client: Client = Depends(get_current_client),
    db: Session = Depends(get_db),
) -> SubscriptionRead:
    """Partially update a webhook subscription owned by the authenticated client."""
    subscription = service.update_subscription(
        db, current_client.id, subscription_id, payload
    )
    return SubscriptionRead.model_validate(subscription)


@router.delete(
    "/{subscription_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a webhook subscription",
)
def delete_subscription_endpoint(
    subscription_id: UUID,
    current_client: Client = Depends(get_current_client),
    db: Session = Depends(get_db),
) -> Response:
    """Delete a webhook subscription owned by the authenticated client."""
    service.delete_subscription(db, current_client.id, subscription_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
