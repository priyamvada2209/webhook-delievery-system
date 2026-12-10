"""Tests for GET /api/v1/subscriptions/{subscription_id}."""

from uuid import uuid4

from fastapi.testclient import TestClient


def test_get_subscription_existing(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Fetching an existing subscription returns 200 without exposing secret."""
    created = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/webhooks",
            "event_types": ["order.created"],
        },
        headers=client_headers,
    ).json()

    response = client.get(
        f"/api/v1/subscriptions/{created['id']}",
        headers=client_headers,
    )

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == created["id"]
    assert data["url"] == "https://example.com/webhooks"
    assert data["event_types"] == ["order.created"]
    assert data["is_active"] is True
    assert "secret" not in data


def test_get_subscription_nonexistent(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Fetching a nonexistent subscription ID returns 404."""
    response = client.get(
        f"/api/v1/subscriptions/{uuid4()}",
        headers=client_headers,
    )

    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "SUBSCRIPTION_NOT_FOUND"
