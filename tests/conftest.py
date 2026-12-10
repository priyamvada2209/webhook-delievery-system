"""Pytest fixtures for isolated PostgreSQL database and FastAPI TestClient."""

from collections.abc import Generator

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.clients.models import Client
from app.clients.schemas import ClientCreate
from app.clients.service import create_client
from app.config import get_settings
from app.database import get_db
from app.main import app


def _get_test_database_url() -> str:
    """Return the isolated test database URL, refusing to fall back to dev/prod."""
    settings = get_settings()
    if not settings.test_database_url:
        raise RuntimeError(
            "TEST_DATABASE_URL must be configured to run the test suite safely."
        )
    if settings.test_database_url == settings.database_url:
        raise RuntimeError(
            "TEST_DATABASE_URL must be distinct from DATABASE_URL."
        )
    return settings.test_database_url


TEST_DATABASE_URL = _get_test_database_url()

test_engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
TestingSessionLocal = sessionmaker(
    bind=test_engine,
    autocommit=False,
    autoflush=False,
    class_=Session,
)


@pytest.fixture(scope="session", autouse=True)
def apply_test_migrations() -> Generator[None, None, None]:
    """Run Alembic migrations against the isolated test database."""
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(alembic_cfg, "head")
    yield
    command.downgrade(alembic_cfg, "base")
    test_engine.dispose()


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    """Provide a clean database session for each test."""
    session = TestingSessionLocal()
    session.execute(
        text(
            "TRUNCATE TABLE deliveries, events, subscriptions, clients "
            "RESTART IDENTITY CASCADE"
        )
    )
    session.commit()
    try:
        yield session
    finally:
        session.rollback()
        session.execute(
            text(
                "TRUNCATE TABLE deliveries, events, subscriptions, clients "
                "RESTART IDENTITY CASCADE"
            )
        )
        session.commit()
        session.close()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    """Provide a FastAPI TestClient wired to the isolated test database session."""

    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def admin_headers() -> dict[str, str]:
    """Return headers with the configured X-Admin-API-Key."""
    return {"X-Admin-API-Key": get_settings().admin_api_key}


@pytest.fixture()
def auth_client_and_headers(
    db_session: Session,
) -> tuple[Client, dict[str, str]]:
    """Create a primary active test client and return (Client, X-API-Key headers)."""
    api_client, raw_key = create_client(db_session, ClientCreate(name="Client A"))
    return api_client, {"X-API-Key": raw_key}


@pytest.fixture()
def client_headers(
    auth_client_and_headers: tuple[Client, dict[str, str]],
) -> dict[str, str]:
    """Return X-API-Key headers for the primary test client."""
    return auth_client_and_headers[1]


@pytest.fixture()
def second_client_and_headers(
    db_session: Session,
) -> tuple[Client, dict[str, str]]:
    """Create a secondary active test client for isolation tests."""
    api_client, raw_key = create_client(db_session, ClientCreate(name="Client B"))
    return api_client, {"X-API-Key": raw_key}
