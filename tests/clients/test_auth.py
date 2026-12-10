"""Tests for X-API-Key client authentication dependency."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.clients.schemas import ClientCreate
from app.clients.service import create_client


def test_valid_api_key_authenticates_successfully(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """A valid active client API key authenticates successfully."""
    response = client.get("/api/v1/subscriptions", headers=client_headers)
    assert response.status_code == 200


def test_invalid_api_key_returns_401(client: TestClient) -> None:
    """An unknown API key is rejected with HTTP 401."""
    response = client.get(
        "/api/v1/subscriptions",
        headers={"X-API-Key": "whk_invalid_key_does_not_exist"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_API_KEY"


def test_missing_api_key_returns_401(client: TestClient) -> None:
    """Missing X-API-Key header is rejected with HTTP 401."""
    response = client.get("/api/v1/subscriptions")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "MISSING_API_KEY"


def test_inactive_client_returns_403(
    client: TestClient,
    db_session: Session,
) -> None:
    """An inactive client's API key is rejected with HTTP 403."""
    api_client, raw_key = create_client(db_session, ClientCreate(name="Disabled Store"))
    api_client.is_active = False
    db_session.commit()

    response = client.get(
        "/api/v1/subscriptions",
        headers={"X-API-Key": raw_key},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "INACTIVE_CLIENT"
