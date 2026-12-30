import logging
from sqlalchemy import inspect, text
from app.db.base import engine, Base

logger = logging.getLogger(__name__)


def _ensure_user_columns(sync_conn):
    """
    Idempotent lightweight migration for existing deployments where `users`
    already exists without newly added preference columns.
    """
    inspector = inspect(sync_conn)
    if "users" not in inspector.get_table_names():
        return
    columns = {col["name"] for col in inspector.get_columns("users")}
    if "preferred_cuisine" not in columns:
        sync_conn.execute(
            text("ALTER TABLE users ADD COLUMN preferred_cuisine VARCHAR(64) NOT NULL DEFAULT 'any'")
        )


async def init_db():
    """
    Initializes database tables on startup.
    No demo/dummy users are seeded.
    """
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_user_columns)
    logger.info("Database schema verified and initialized.")
