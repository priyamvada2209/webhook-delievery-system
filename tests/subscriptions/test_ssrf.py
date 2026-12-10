"""Tests for SSRF URL protections on subscription creation and update."""

import socket

import pytest
from fastapi.testclient import TestClient

BLOCKED_SSRF_URLS = [
    "http://localhost/webhooks",
    "https://api.localhost/webhooks",
    "http://metadata.google.internal/computeMetadata/v1/",
    "http://internal-service.internal/webhooks",
    "http://printer.local/webhooks",
    "http://127.0.0.1/webhooks",
    "http://10.0.0.5/webhooks",
    "http://172.16.0.10/webhooks",
    "http://192.168.1.1/webhooks",
    "http://169.254.169.254/latest/meta-data/",
    "http://0.0.0.0/webhooks",
    "http://[::1]/webhooks",
    "http://[::ffff:127.0.0.1]/webhooks",
    "https://user:password@example.com/webhooks",
]


@pytest.mark.parametrize("blocked_url", BLOCKED_SSRF_URLS)
def test_create_subscription_blocks_ssrf_urls(
    client: TestClient,
    client_headers: dict[str, str],
    blocked_url: str,
) -> None:
    """POST rejects internal hostnames, private/loopback IPs, and embedded credentials."""
    response = client.post(
        "/api/v1/subscriptions",
        json={"url": blocked_url, "event_types": ["order.created"]},
        headers=client_headers,
    )
    assert response.status_code == 422


@pytest.mark.parametrize("blocked_url", BLOCKED_SSRF_URLS)
def test_update_subscription_blocks_ssrf_urls(
    client: TestClient,
    client_headers: dict[str, str],
    blocked_url: str,
) -> None:
    """PATCH rejects internal hostnames, private/loopback IPs, and embedded credentials."""
    created = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://example.com/webhooks",
            "event_types": ["order.created"],
        },
        headers=client_headers,
    )
    assert created.status_code == 201
    sub_id = created.json()["id"]

    response = client.patch(
        f"/api/v1/subscriptions/{sub_id}",
        json={"url": blocked_url},
        headers=client_headers,
    )
    assert response.status_code == 422


def test_create_subscription_blocks_dns_resolving_to_private_ip(
    client: TestClient,
    client_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Domains resolving to private/loopback IPs are rejected via DNS check."""

    def fake_getaddrinfo(*_args: object, **_kwargs: object) -> list[tuple]:
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("127.0.0.1", 443),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    response = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://rebind.example.com/webhooks",
            "event_types": ["order.created"],
        },
        headers=client_headers,
    )
    assert response.status_code == 422


def test_create_subscription_allows_public_ip(
    client: TestClient,
    client_headers: dict[str, str],
) -> None:
    """Globally routable public IP addresses are accepted."""
    response = client.post(
        "/api/v1/subscriptions",
        json={
            "url": "https://93.184.216.34/webhooks",
            "event_types": ["order.created"],
        },
        headers=client_headers,
    )
    assert response.status_code == 201
