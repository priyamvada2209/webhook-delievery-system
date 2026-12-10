"""Celery tasks for dispatching and executing webhook deliveries."""

from uuid import UUID

from app.clients.models import Client  # noqa: F401
from app.config import get_settings
from app.core.logging import get_logger
from app.database import SessionLocal
from app.deliveries import service
from app.worker.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(name="app.worker.tasks.dispatch_due_deliveries_task")
def dispatch_due_deliveries_task() -> int:
    """Recover stale processing leases, claim due deliveries, and enqueue worker tasks."""
    settings = get_settings()
    with SessionLocal() as db:
        service.recover_stale_processing_deliveries(
            db, settings.processing_lease_seconds
        )
        claimed = service.claim_due_deliveries(db, settings.dispatcher_batch_size)

        dispatched_count = 0
        for delivery_id, claim_token in claimed:
            try:
                deliver_webhook_task.delay(str(delivery_id), str(claim_token))
                dispatched_count += 1
            except Exception:
                logger.exception(
                    "Failed to enqueue delivery id=%s; releasing claim",
                    delivery_id,
                )
                try:
                    service.release_claim_on_enqueue_failure(db, delivery_id, claim_token)
                except Exception:
                    db.rollback()
                    logger.exception(
                        "Failed to release claim for delivery id=%s",
                        delivery_id,
                    )

    return dispatched_count


@celery_app.task(name="app.worker.tasks.deliver_webhook_task")
def deliver_webhook_task(delivery_id: str, claim_token: str) -> str:
    """Execute a single claimed webhook delivery."""
    with SessionLocal() as db:
        return service.execute_delivery(db, UUID(delivery_id), UUID(claim_token))
