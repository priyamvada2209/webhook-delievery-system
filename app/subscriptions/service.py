"""Business logic for managing client-scoped webhook subscriptions."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.core.logging import get_logger
from app.core.security import decrypt_secret, encrypt_secret, generate_webhook_secret
from app.subscriptions.models import Subscription
from app.subscriptions.schemas import SubscriptionCreate, SubscriptionUpdate

logger = get_logger(__name__)


def create_subscription(
    db: Session,
    client_id: UUID,
    payload: SubscriptionCreate,
) -> tuple[Subscription, str]:
    """Create and persist a new webhook subscription owned by the authenticated client."""
    raw_secret = generate_webhook_secret()
    encrypted_secret = encrypt_secret(raw_secret)

    subscription = Subscription(
        client_id=client_id,
        url=str(payload.url),
        secret=encrypted_secret,
        event_types=payload.event_types,
        is_active=True,
    )
    db.add(subscription)
    db.commit()
    db.refresh(subscription)
    logger.info("Created subscription id=%s client_id=%s", subscription.id, client_id)
    return subscription, raw_secret


def get_decrypted_secret(subscription: Subscription) -> str:
    """Decrypt a subscription's stored secret for internal delivery signing."""
    return decrypt_secret(subscription.secret)


def list_subscriptions(db: Session, client_id: UUID) -> list[Subscription]:
    """Return all registered subscriptions belonging to the authenticated client."""
    stmt = (
        select(Subscription)
        .where(Subscription.client_id == client_id)
        .order_by(Subscription.created_at.desc())
    )
    return list(db.scalars(stmt).all())


def get_subscription(
    db: Session,
    client_id: UUID,
    subscription_id: UUID,
) -> Subscription:
    """Fetch a subscription owned by the authenticated client or raise NotFoundError."""
    stmt = select(Subscription).where(
        Subscription.id == subscription_id,
        Subscription.client_id == client_id,
    )
    subscription = db.scalar(stmt)
    if subscription is None:
        raise NotFoundError(
            code="SUBSCRIPTION_NOT_FOUND",
            message=f"Subscription '{subscription_id}' was not found.",
            metadata={"subscription_id": str(subscription_id)},
        )
    return subscription


def update_subscription(
    db: Session,
    client_id: UUID,
    subscription_id: UUID,
    payload: SubscriptionUpdate,
) -> Subscription:
    """Apply partial updates to an existing subscription owned by the client."""
    subscription = get_subscription(db, client_id, subscription_id)
    update_data = payload.model_dump(exclude_unset=True)

    if "url" in update_data:
        subscription.url = str(update_data["url"])
    if "event_types" in update_data:
        subscription.event_types = update_data["event_types"]
    if "is_active" in update_data:
        subscription.is_active = update_data["is_active"]

    if update_data:
        db.commit()
        db.refresh(subscription)
        logger.info(
            "Updated subscription id=%s client_id=%s fields=%s",
            subscription.id,
            client_id,
            sorted(update_data.keys()),
        )

    return subscription


def delete_subscription(
    db: Session,
    client_id: UUID,
    subscription_id: UUID,
) -> None:
    """Delete an existing subscription owned by the client."""
    subscription = get_subscription(db, client_id, subscription_id)
    db.delete(subscription)
    db.commit()
    logger.info("Deleted subscription id=%s client_id=%s", subscription_id, client_id)
