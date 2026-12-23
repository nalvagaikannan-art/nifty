from pathlib import Path
import logging
import time

from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.orm import sessionmaker, declarative_base

from app.config import settings

logger = logging.getLogger(__name__)

_DB_TRANSACTION_STARTED_AT = "_nifty_db_transaction_started_at"
_SQLITE_SLOW_TRANSACTION_SECONDS = 1.0


def _normalize_async_database_url(database_url: str) -> str:
    """Convert plain PostgreSQL URLs to SQLAlchemy's asyncpg dialect."""
    if database_url.startswith("postgres://"):
        return "postgresql+asyncpg://" + database_url[len("postgres://"):]
    if database_url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + database_url[len("postgresql://"):]
    return database_url


def _record_transaction_start(connection) -> None:
    """Record the start of a root SQLAlchemy transaction for diagnostics."""
    connection.info[_DB_TRANSACTION_STARTED_AT] = time.monotonic()


def _record_transaction_end(connection) -> None:
    """Log only slow SQLite transactions; never log SQL or bound values."""
    started = connection.info.pop(_DB_TRANSACTION_STARTED_AT, None)
    if started is None or connection.dialect.name != "sqlite":
        return

    elapsed = max(0.0, time.monotonic() - started)
    if elapsed >= _SQLITE_SLOW_TRANSACTION_SECONDS:
        logger.warning(
            "sqlite_slow_transaction duration_ms=%.1f",
            elapsed * 1000,
        )


def _log_sqlite_lock_error(exception_context) -> None:
    """Identify SQLite lock errors without exposing SQL or user data."""
    connection = exception_context.connection
    if connection is None or connection.dialect.name != "sqlite":
        return

    error = exception_context.original_exception
    message = str(error).lower() if error is not None else ""
    if "database is locked" in message or "database table is locked" in message:
        logger.error(
            "sqlite_database_locked error_type=%s",
            type(error).__name__,
        )


DATABASE_URL = settings.database_url
_is_sqlite = not DATABASE_URL or DATABASE_URL.startswith("sqlite")

if not DATABASE_URL:
    db_path = Path(settings.sqlite_db_path).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    DATABASE_URL = f"sqlite+aiosqlite:///{db_path}"
elif not _is_sqlite:
    # Render's managed Postgres (and most hosts) hand out a plain
    # postgres:// or postgresql:// URL — SQLAlchemy's default dialect for
    # that scheme is psycopg2, a SYNC driver, which create_async_engine()
    # below rejects outright. Without this normalisation, wiring
    # render.yaml's `fromDatabase` DATABASE_URL straight into this app
    # would fail at startup every time (review #17's exact failure mode,
    # just one layer deeper — the driver was missing there, the DIALECT
    # marker is missing here). Rewrite to the asyncpg dialect transparently
    # so a bare Render/Heroku-style URL just works.
    DATABASE_URL = _normalize_async_database_url(DATABASE_URL)

engine_kwargs = {"echo": False}
if _is_sqlite:
    # WAL improves reliability for the live dashboard + accuracy writer.
    engine_kwargs["connect_args"] = {"timeout": 30}
else:
    engine_kwargs.update({"pool_size": 10, "max_overflow": 5, "pool_pre_ping": True})

engine = create_async_engine(DATABASE_URL, **engine_kwargs)
if _is_sqlite:
    # Measure complete SQLite transaction lifetimes across every session.
    # This is diagnostic only: it does not serialize writers or alter data.
    event.listen(engine.sync_engine, "begin", _record_transaction_start)
    event.listen(engine.sync_engine, "commit", _record_transaction_end)
    event.listen(engine.sync_engine, "rollback", _record_transaction_end)
    event.listen(engine.sync_engine, "handle_error", _log_sqlite_lock_error)

AsyncSessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
Base = declarative_base()


async def get_db():
    async with AsyncSessionLocal() as session:
        yield session
