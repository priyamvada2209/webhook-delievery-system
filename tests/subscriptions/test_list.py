"""Tests for GET /api/v1/subscriptions."""

from fastapi.testclient import TestClient


def test_list_subscriptions_empty(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Listing subscriptions when none exist returns an empty list."""
    response = client.get("/api/v1/subscriptions", headers=client_headers)

    assert response.status_code == 200
    assert response.json() == []


def test_list_subscriptions_returns_all_without_secrets(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Listing subscriptions returns all created records and omits secrets."""
    first = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/webhooks/1",
            "event_types": ["order.created"],
        },
        headers=client_headers,
    )
    second = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/webhooks/2",
            "event_types": ["order.updated", "order.cancelled"],
        },
        headers=client_headers,
    )
    assert first.status_code == 201
    assert second.status_code == 201

    response = client.get("/api/v1/subscriptions", headers=client_headers)

    assert response.status_code == 200
    items = response.json()
    assert len(items) == 2
    urls = {item["url"] for item in items}
    assert urls == {
        "https://example.com/webhooks/1",
        "https://example.com/webhooks/2",
    }
    for item in items:
        assert "secret" not in item
