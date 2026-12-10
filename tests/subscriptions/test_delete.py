"""Tests for DELETE /api/v1/subscriptions/{subscription_id}."""

from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.subscriptions.models import Subscription


def test_delete_subscription_success(
    client: TestClient,
    db_session: Session,
    client_headers: dict[str, str],
) -> None:
    """Deleting an existing subscription returns 204 and removes it from DB."""
    created = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/webhooks",
            "event_types": ["order.created"],
        },
        headers=client_headers,
    ).json()
    sub_id = created["id"]

    response = client.delete(
        f"/api/v1/subscriptions/{sub_id}",
        headers=client_headers,
    )

    assert response.status_code == 204
    assert response.content == b""

    # Verify deleted from DB and subsequent GET returns 404
    db_session.expire_all()
    assert db_session.get(Subscription, UUID(sub_id)) is None
    assert (
        client.get(
            f"/api/v1/subscriptions/{sub_id}", headers=client_headers
        ).status_code
        == 404
    )


def test_delete_subscription_nonexistent(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Deleting a nonexistent subscription returns 404."""
    response = client.delete(
        f"/api/v1/subscriptions/{uuid4()}",
        headers=client_headers,
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "SUBSCRIPTION_NOT_FOUND"
