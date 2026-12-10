"""End-to-end integration test using a controlled local HTTP receiver."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients.models import Client
from app.config import get_settings
from app.core.security import verify_webhook_signature
from app.deliveries.models import Delivery, DeliveryAttempt, DeliveryStatus
from app.deliveries.service import claim_due_deliveries, execute_delivery
from app.subscriptions.models import Subscription


def test_end_to_end_event_ingestion_dispatch_and_signed_delivery(
    client: TestClient,
    db_session: Session,
    auth_client_and_headers: tuple[Client, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full flow: ingest event -> claim delivery -> HTTP POST to local receiver -> verify HMAC & DB."""
    received: list[dict[str, object]] = []

    class ReceiverHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            received.append({
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "raw_body": raw_body,
            })
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"received")

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), ReceiverHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    monkeypatch.setenv("ALLOW_PRIVATE_WEBHOOK_TARGETS", "true")
    get_settings.cache_clear()
    try:
        _, headers = auth_client_and_headers

        # Register subscription via API with public URL, then point to local receiver
        # under explicit test override to exercise full delivery pipeline.
        sub_resp = client.post(
            "/api/v1/subscriptions",
            json={"url": "https://example.com/hook", "event_types": ["order.created"]},
            headers=headers,
        )
        assert sub_resp.status_code == 201
        sub_data = sub_resp.json()
        plaintext_secret = sub_data["secret"]

        db_sub = db_session.get(Subscription, UUID(sub_data["id"]))
        assert db_sub is not None
        db_sub.url = f"http://127.0.0.1:{port}/webhook"
        db_session.commit()

        event_resp = client.post(
            "/api/v1/events",
            json={
                "event_type": "order.created",
                "payload": {"order_id": "ord_999", "amount": 2500, "currency": "INR"},
            },
            headers=headers,
        )
        assert event_resp.status_code == 202
        event_id = event_resp.json()["event_id"]

        claimed = claim_due_deliveries(db_session, batch_size=10)
        assert len(claimed) == 1
        delivery_id, claim_token = claimed[0]

        outcome = execute_delivery(db_session, delivery_id, claim_token)
        assert outcome == "succeeded"
    finally:
        server.shutdown()
        server.server_close()
        monkeypatch.delenv("ALLOW_PRIVATE_WEBHOOK_TARGETS", raising=False)
        get_settings.cache_clear()

    assert len(received) == 1
    req = received[0]
    req_headers = req["headers"]
    raw_body = req["raw_body"]
    assert isinstance(req_headers, dict)
    assert isinstance(raw_body, bytes)

    body_json = json.loads(raw_body.decode("utf-8"))
    assert body_json["id"] == event_id
    assert body_json["type"] == "order.created"
    assert body_json["data"] == {"order_id": "ord_999", "amount": 2500, "currency": "INR"}

    assert req_headers["x-webhook-id"] == event_id
    assert req_headers["x-webhook-event"] == "order.created"
    assert req_headers["x-webhook-delivery"] == str(delivery_id)
    assert verify_webhook_signature(
        plaintext_secret,
        req_headers["x-webhook-timestamp"],
        raw_body,
        req_headers["x-webhook-signature"],
    )

    delivery = db_session.get(Delivery, delivery_id)
    assert delivery is not None
    assert delivery.status == DeliveryStatus.SUCCEEDED.value
    assert delivery.attempts == 1
    assert delivery.response_status_code == 200
    assert delivery.completed_at is not None

    attempt = db_session.scalar(
        select(DeliveryAttempt).where(DeliveryAttempt.delivery_id == delivery_id)
    )
    assert attempt is not None
    assert attempt.attempt_number == 1
    assert attempt.succeeded is True
    assert attempt.response_body == "received"
