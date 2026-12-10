"""Tests for database session dependency, Subscription model defaults, and secret encryption."""

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.security import decrypt_secret, encrypt_secret
from app.database import get_db
from app.subscriptions.models import Subscription


def test_get_db_dependency_yields_active_session() -> None:
    """get_db yields an open SQLAlchemy Session and closes it on exit."""
    generator = get_db()
    session = next(generator)
    assert isinstance(session, Session)
    assert session.is_active

    # Exhaust generator to trigger finally: session.close()
    try:
        next(generator)
    except StopIteration:
        pass


def test_subscription_model_defaults_and_timestamps(db_session: Session) -> None:
    """Subscription model sets default id, is_active, created_at, and updated_at."""
    subscription = Subscription(
        url="https://example.com/db-test",
        secret="whsec_test_secret_value",
        event_types=["invoice.paid"],
    )
    db_session.add(subscription)
    db_session.commit()
    db_session.refresh(subscription)

    assert subscription.id is not None
    assert subscription.is_active is True
    assert subscription.created_at is not None
    assert subscription.updated_at is not None

    # Verify PostgreSQL JSONB storage directly
    stored_type = db_session.execute(
        text("SELECT pg_typeof(event_types)::text FROM subscriptions WHERE id = :id"),
        {"id": subscription.id},
    ).scalar_one()
    assert stored_type == "jsonb"


def test_secret_encrypt_and_decrypt_roundtrip() -> None:
    """Fernet encryption produces ciphertext distinct from plaintext and decrypts cleanly."""
    plaintext = "whsec_example_secret_123456"
    ciphertext = encrypt_secret(plaintext)

    assert ciphertext != plaintext
    assert decrypt_secret(ciphertext) == plaintext
