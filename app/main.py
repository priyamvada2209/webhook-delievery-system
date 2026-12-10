"""FastAPI application entry point."""

from fastapi import FastAPI

from app.clients.routes import router as clients_router
from app.config import get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.events.routes import router as events_router
from app.subscriptions.routes import router as subscriptions_router


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    configure_logging()
    settings = get_settings()

    application = FastAPI(
        title=settings.app_name,
        version="0.1.0",
        description="Reliable Webhook Delivery System API",
        debug=settings.debug,
    )
    register_exception_handlers(application)
    application.include_router(clients_router)
    application.include_router(subscriptions_router)
    application.include_router(events_router)

    @application.get("/health", tags=["Health"])
    def health_check() -> dict[str, str]:
        """Return service health status."""
        return {"status": "ok"}

    return application


app = create_app()
