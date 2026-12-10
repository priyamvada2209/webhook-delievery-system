"""Business logic for client provisioning and API-key lookup."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clients.models import Client
from app.clients.schemas import ClientCreate
from app.core.logging import get_logger
from app.core.security import generate_client_api_key, hash_api_key

logger = get_logger(__name__)


def create_client(db: Session, payload: ClientCreate) -> tuple[Client, str]:
    """Create a new client and return it alongside its one-time plaintext API key."""
    raw_api_key = generate_client_api_key()
    key_hash = hash_api_key(raw_api_key)

    client = Client(
        name=payload.name,
        api_key_hash=key_hash,
        is_active=True,
    )
    db.add(client)
    db.commit()
    db.refresh(client)
    logger.info("Created client id=%s name=%s", client.id, client.name)
    return client, raw_api_key


def get_client_by_api_key(db: Session, api_key: str) -> Client | None:
    """Look up a client by hashing the provided plaintext API key."""
    key_hash = hash_api_key(api_key)
    stmt = select(Client).where(Client.api_key_hash == key_hash)
    return db.scalar(stmt)
