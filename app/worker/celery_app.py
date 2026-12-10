"""Celery application and Beat schedule configuration."""

from celery import Celery

from app.config import get_settings

settings = get_settings()

celery_app = Celery(
    "webhook_delivery",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.worker.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "dispatch-due-webhook-deliveries": {
            "task": "app.worker.tasks.dispatch_due_deliveries_task",
            "schedule": float(settings.dispatcher_interval_seconds),
        }
    },
)
