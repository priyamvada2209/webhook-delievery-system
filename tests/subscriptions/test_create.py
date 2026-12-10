"""Tests for POST /api/v1/subscriptions."""

from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.subscriptions import service
from app.subscriptions.models import Subscription


def test_create_subscription_success_and_encrypted_secret(
    client: TestClient,
    db_session: Session,
    client_headers: dict[str, str],
) -> None:
    """Creating a valid subscription returns 201 with plaintext secret and stores encrypted secret."""
    payload = {
        "url": "https://example.com/webhooks",
        "event_types": ["order.created", "order.updated"],
    }

    response = client.post(
        "/api/v1/subscriptions", json=payload, headers=client_headers
    )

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

    # Verify database stores encrypted secret, not plaintext
    db_record = db_session.get(Subscription, subscription_id)
    assert db_record is not None
    assert db_record.url == "https://example.com/webhooks"
    assert db_record.event_types == ["order.created", "order.updated"]
    assert db_record.is_active is True
    assert db_record.secret != data["secret"]
    assert not db_record.secret.startswith("whsec_")
    assert service.get_decrypted_secret(db_record) == data["secret"]


def test_create_subscription_accepts_arbitrary_event_types(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Arbitrary non-empty event type strings are accepted without format restrictions."""
    arbitrary_events = [
        "order:created",
        "billing/invoice.paid",
        "v2#custom event",
        "*",
    ]
    response = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/webhooks",
            "event_types": arbitrary_events,
        },
        headers=client_headers,
    )

    assert response.status_code == 201
    assert response.json()["event_types"] == arbitrary_events


def test_create_subscription_invalid_url(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Submitting a malformed or non-HTTP URL returns 422."""
    for bad_url in ["not-a-url", "ftp://example.com/webhooks", ""]:
        response = client.post(
            "/api/v1/subscriptions",
            json={"url": bad_url, "event_types": ["order.created"]},
            headers=client_headers,
        )
        assert response.status_code == 422


def test_create_subscription_missing_required_fields(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Omitting url or event_types returns 422."""
    response_missing_url = client.post(
        "/api/v1/subscriptions",
        json={"event_types": ["order.created"]},
        headers=client_headers,
    )
    assert response_missing_url.status_code == 422

    response_missing_events = client.post(
        "/api/v1/subscriptions",
        json={"url": "https://example.com/webhooks"},
        headers=client_headers,
    )
    assert response_missing_events.status_code == 422


def test_create_subscription_invalid_or_duplicate_event_types(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Empty, whitespace-only, or duplicate event_types return 422."""
    invalid_lists = [
        [],
        [""],
        ["   "],
        ["order.created", ""],
        ["order.created", "order.created"],
        ["order.created", " order.created "],
    ]
    for bad_events in invalid_lists:
        response = client.post(
            "/api/v1/subscriptions",
            json={
                "url": "https://example.com/webhooks",
                "event_types": bad_events,
            },
            headers=client_headers,
        )
        assert response.status_code == 422
