import logging
from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings

logger = logging.getLogger(__name__)

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_recycle=1800,
    pool_size=5,
    max_overflow=10,
    connect_args={"connect_timeout": 5},
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
)


def get_db() -> Generator[Session, None, None]:
    """Provide a scoped SQLAlchemy session per request and close it afterward."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db_connection() -> tuple[bool, str]:
    """Safely verify database connectivity without exposing credentials."""
    has_config = getattr(
        settings,
        "has_database_config",
        bool(getattr(settings, "db_user", "") and getattr(settings, "db_name", "")),
    )
    if not has_config:
        logger.warning("Database connection check skipped: incomplete configuration.")
        return False, "Database configuration is incomplete."

    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True, "Database connection succeeded."
    except SQLAlchemyError as exc:
        logger.warning("Database connection check failed: %s", type(exc).__name__)
        return False, "Database connection failed."
