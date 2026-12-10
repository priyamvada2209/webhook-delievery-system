"""Tests for PATCH /api/v1/subscriptions/{subscription_id}."""

from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.subscriptions import service
from app.subscriptions.models import Subscription


def test_update_subscription_partial_and_individual_fields(
    client: TestClient,
    db_session: Session,
    client_headers: dict[str, str],
) -> None:
    """PATCH updates only supplied fields, accepts arbitrary event types, and preserves encrypted secret."""
    created = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/webhooks",
            "event_types": ["order.created"],
        },
        headers=client_headers,
    ).json()
    sub_id = created["id"]

    # Update only is_active
    resp_active = client.patch(
        f"/api/v1/subscriptions/{sub_id}",
        json={"is_active": False},
        headers=client_headers,
    )
    assert resp_active.status_code == 200
    data_active = resp_active.json()
    assert data_active["is_active"] is False
    assert data_active["url"] == "https://example.com/webhooks"
    assert data_active["event_types"] == ["order.created"]
    assert "secret" not in data_active

    # Update only url
    resp_url = client.patch(
        f"/api/v1/subscriptions/{sub_id}",
        json={"url": "https://updated.example.com/hook"},
        headers=client_headers,
    )
    assert resp_url.status_code == 200
    data_url = resp_url.json()
    assert data_url["url"] == "https://updated.example.com/hook"
    assert data_url["is_active"] is False
    assert data_url["event_types"] == ["order.created"]
    assert "secret" not in data_url

    # Update only event_types with arbitrary formats
    resp_events = client.patch(
        f"/api/v1/subscriptions/{sub_id}",
        json={"event_types": ["payment:succeeded", "billing/refund#v2"]},
        headers=client_headers,
    )
    assert resp_events.status_code == 200
    data_events = resp_events.json()
    assert data_events["event_types"] == ["payment:succeeded", "billing/refund#v2"]
    assert data_events["url"] == "https://updated.example.com/hook"
    assert data_events["is_active"] is False
    assert "secret" not in data_events

    # Verify persisted state and preserved encrypted secret in DB
    db_record = db_session.get(Subscription, UUID(sub_id))
    assert db_record is not None
    assert db_record.url == "https://updated.example.com/hook"
    assert db_record.event_types == ["payment:succeeded", "billing/refund#v2"]
    assert db_record.is_active is False
    assert db_record.secret != created["secret"]
    assert service.get_decrypted_secret(db_record) == created["secret"]


def test_update_subscription_nonexistent(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Updating a nonexistent subscription returns 404."""
    response = client.patch(
        f"/api/v1/subscriptions/{uuid4()}",
        json={"is_active": False},
        headers=client_headers,
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "SUBSCRIPTION_NOT_FOUND"


def test_update_subscription_invalid_data(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Updating with invalid URL, empty/whitespace/duplicate event_types, or explicit null returns 422."""
    created = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/webhooks",
            "event_types": ["order.created"],
        },
        headers=client_headers,
    ).json()
    sub_id = created["id"]

    invalid_payloads = [
        {"url": "invalid-url"},
        {"event_types": []},
        {"event_types": [""]},
        {"event_types": ["   "]},
        {"event_types": ["dup.event", "dup.event"]},
        {"event_types": ["dup.event", " dup.event "]},
        {"url": None},
        {"event_types": None},
        {"is_active": None},
    ]
    for payload in invalid_payloads:
        response = client.patch(
            f"/api/v1/subscriptions/{sub_id}",
            json=payload,
            headers=client_headers,
        )
        assert response.status_code == 422
