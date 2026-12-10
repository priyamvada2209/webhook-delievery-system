"""Business logic for managing webhook subscriptions."""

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
    payload: SubscriptionCreate,
) -> tuple[Subscription, str]:
    """Create and persist a new webhook subscription with an encrypted secret.

    Returns the persisted Subscription ORM object and the original plaintext secret
    so it can be returned once in the creation response.
    """
    raw_secret = generate_webhook_secret()
    encrypted_secret = encrypt_secret(raw_secret)

    subscription = Subscription(
        url=str(payload.url),
        secret=encrypted_secret,
        event_types=payload.event_types,
        is_active=True,
    )
    db.add(subscription)
    db.commit()
    db.refresh(subscription)
    logger.info("Created subscription id=%s", subscription.id)
    return subscription, raw_secret


def get_decrypted_secret(subscription: Subscription) -> str:
    """Decrypt a subscription's stored secret for internal delivery signing."""
    return decrypt_secret(subscription.secret)


def list_subscriptions(db: Session) -> list[Subscription]:
    """Return all registered subscriptions ordered by newest first."""
    stmt = select(Subscription).order_by(Subscription.created_at.desc())
    return list(db.scalars(stmt).all())


def get_subscription(db: Session, subscription_id: UUID) -> Subscription:
    """Fetch a subscription by ID or raise NotFoundError."""
    subscription = db.get(Subscription, subscription_id)
    if subscription is None:
        raise NotFoundError(
            code="SUBSCRIPTION_NOT_FOUND",
            message=f"Subscription '{subscription_id}' was not found.",
            metadata={"subscription_id": str(subscription_id)},
        )
    return subscription


def update_subscription(
    db: Session,
    subscription_id: UUID,
    payload: SubscriptionUpdate,
) -> Subscription:
    """Apply partial updates to an existing subscription."""
    subscription = get_subscription(db, subscription_id)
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
            "Updated subscription id=%s fields=%s",
            subscription.id,
            sorted(update_data.keys()),
        )

    return subscription


def delete_subscription(db: Session, subscription_id: UUID) -> None:
    """Delete an existing subscription by ID."""
    subscription = get_subscription(db, subscription_id)
    db.delete(subscription)
    db.commit()
    logger.info("Deleted subscription id=%s", subscription_id)
