"""Tests for POST /api/v1/subscriptions."""

from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.subscriptions.models import Subscription


def test_create_subscription_success(
    client: TestClient, db_session: Session
) -> None:
    """Creating a valid subscription returns 201, generates secret, and persists to DB."""
    payload = {
        "url": "https://example.com/webhooks",
        "event_types": ["order.created", "order.updated"],
    }

    response = client.post("/api/v1/subscriptions", json=payload)

    assert response.status_code == 201
    data = response.json()
    subscription_id = UUID(data["id"])
    assert data["url"] == "https://example.com/webhooks"
    assert data["event_types"] == ["order.created", "order.updated"]
    assert data["is_active"] is True
    assert data["secret"].startswith("whsec_")
    assert len(data["secret"]) > 20
    assert data["created_at"] is not None
    assert data["updated_at"] is not None

    # Verify actual database persistence
    db_record = db_session.get(Subscription, subscription_id)
    assert db_record is not None
    assert db_record.url == "https://example.com/webhooks"
    assert db_record.event_types == ["order.created", "order.updated"]
    assert db_record.is_active is True
    assert db_record.secret == data["secret"]


def test_create_subscription_invalid_url(client: TestClient) -> None:
    """Submitting a malformed or non-HTTP URL returns 422."""
    for bad_url in ["not-a-url", "ftp://example.com/webhooks", ""]:
        response = client.post(
            "/api/v1/subscriptions",
            json={"url": bad_url, "event_types": ["order.created"]},
        )
        assert response.status_code == 422


def test_create_subscription_missing_required_fields(
    client: TestClient,
) -> None:
    """Omitting url or event_types returns 422."""
    response_missing_url = client.post(
        "/api/v1/subscriptions",
        json={"event_types": ["order.created"]},
    )
    assert response_missing_url.status_code == 422

    response_missing_events = client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/webhooks"},
    )
    assert response_missing_events.status_code == 422


def test_create_subscription_invalid_event_types(client: TestClient) -> None:
    """Submitting empty or malformed event_types returns 422."""
    for bad_events in [[], [""], ["invalid event!"], ["order..created"]]:
        response = client.post(
            "/api/v1/subscriptions",
            json={
                "url": "https://example.com/webhooks",
                "event_types": bad_events,
            },
        )
        assert response.status_code == 422
