import pytest

from app.db_lifecycle import initialize_database_schema


class _FakeConnection:
    def __init__(self):
        self.schema_callbacks = []
        self.statements = []

    async def run_sync(self, callback):
        self.schema_callbacks.append(callback)
        callback(object())

    async def exec_driver_sql(self, statement):
        self.statements.append(statement)
        if statement.startswith("PRAGMA table_info"):
            return []


class _FakeBegin:
    def __init__(self, connection):
        self.connection = connection

    async def __aenter__(self):
        return self.connection

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeEngine:
    def __init__(self, drivername):
        self.url = type("URL", (), {"drivername": drivername})()
        self.connection = _FakeConnection()

    def begin(self):
        return _FakeBegin(self.connection)


class _FakeMetadata:
    def __init__(self):
        self.create_all_calls = 0

    def create_all(self, connection):
        self.create_all_calls += 1


@pytest.mark.asyncio
async def test_schema_is_created_once_for_postgresql_without_sqlite_pragmas():
    engine = _FakeEngine("postgresql+asyncpg")
    metadata = _FakeMetadata()

    await initialize_database_schema(engine, metadata)

    assert metadata.create_all_calls == 1
    assert len(engine.connection.schema_callbacks) == 1
    assert engine.connection.statements == [
        "ALTER TABLE option_quote_history "
        "ADD COLUMN IF NOT EXISTS ws_last_traded_timestamp VARCHAR"
    ]


@pytest.mark.asyncio
async def test_sqlite_schema_initialization_applies_wal_pragmas():
    engine = _FakeEngine("sqlite+aiosqlite")
    metadata = _FakeMetadata()

    await initialize_database_schema(engine, metadata)

    assert len(engine.connection.schema_callbacks) == 1
    assert engine.connection.statements == [
        "PRAGMA table_info(option_quote_history)",
        "ALTER TABLE option_quote_history "
        "ADD COLUMN ws_last_traded_timestamp VARCHAR",
        "PRAGMA journal_mode=WAL",
        "PRAGMA synchronous=NORMAL",
    ]


class _FailingConnection(_FakeConnection):
    async def run_sync(self, callback):
        raise RuntimeError("database unavailable")


class _FailingEngine(_FakeEngine):
    def __init__(self):
        super().__init__("postgresql+asyncpg")
        self.connection = _FailingConnection()


@pytest.mark.asyncio
async def test_database_initialization_error_propagates_and_blocks_startup():
    engine = _FailingEngine()
    metadata = _FakeMetadata()

    with pytest.raises(RuntimeError, match="database unavailable"):
        await initialize_database_schema(engine, metadata)


@pytest.mark.asyncio
async def test_real_sqlite_schema_initialization_preserves_existing_rows_and_is_idempotent(tmp_path):
    """Exercise the production initializer against a disposable real SQLite file.

    This is a synthetic compatibility fixture, not a substitute for rehearsing
    against a consistent copy of the production database.
    """
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    # Import the application entrypoint so every model module registered by
    # the real startup path is present in Base.metadata.
    import app.main  # noqa: F401
    from app.database import Base

    db_path = tmp_path / "schema_rehearsal.sqlite3"
    test_engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        connect_args={"timeout": 30},
    )
    try:
        async with test_engine.begin() as conn:
            # A small pre-existing-table fixture proves create_all does not
            # drop/rebuild an existing table or erase its data.
            await conn.exec_driver_sql(
                "CREATE TABLE daily_signal_ledger "
                "(id INTEGER PRIMARY KEY, ledger_key VARCHAR NOT NULL UNIQUE)"
            )
            await conn.exec_driver_sql(
                "INSERT INTO daily_signal_ledger (id, ledger_key) "
                "VALUES (701, 'preserve-existing-ledger-row')"
            )
            await conn.exec_driver_sql(
                "CREATE TABLE option_quote_history "
                "(id INTEGER PRIMARY KEY, symbol VARCHAR NOT NULL)"
            )
            await conn.exec_driver_sql(
                "INSERT INTO option_quote_history (id, symbol) "
                "VALUES (801, 'NIFTY26DEC25000CE')"
            )

        await initialize_database_schema(test_engine, Base.metadata)

        async with test_engine.connect() as conn:
            existing = (
                await conn.execute(
                    text(
                        "SELECT id, ledger_key FROM daily_signal_ledger "
                        "WHERE id = 701"
                    )
                )
            ).one()
            assert tuple(existing) == (701, "preserve-existing-ledger-row")

            quote = (
                await conn.execute(
                    text(
                        "SELECT id, symbol FROM option_quote_history WHERE id = 801"
                    )
                )
            ).one()
            assert tuple(quote) == (801, "NIFTY26DEC25000CE")
            quote_columns = (
                await conn.exec_driver_sql(
                    "PRAGMA table_info(option_quote_history)"
                )
            ).all()
            assert "ws_last_traded_timestamp" in {
                column[1] for column in quote_columns
            }

            columns = (
                await conn.exec_driver_sql("PRAGMA table_info(daily_signal_ledger)")
            ).all()
            assert [column[1] for column in columns] == ["id", "ledger_key"]

            tables = set(
                (
                    await conn.exec_driver_sql(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                ).scalars().all()
            )
            assert {
                "shadow_paper_outcomes",
                "daily_closing_reports",
                "futures_candles",
                "opportunity_ledger",
                "candidate_forward_outcomes",
            }.issubset(tables)
            assert (
                await conn.exec_driver_sql("PRAGMA quick_check")
            ).scalar_one() == "ok"

        # A second startup must be harmless and preserve the same row.
        await initialize_database_schema(test_engine, Base.metadata)
        async with test_engine.connect() as conn:
            assert (
                await conn.exec_driver_sql(
                    "SELECT COUNT(*) FROM daily_signal_ledger"
                )
            ).scalar_one() == 1
            assert (
                await conn.exec_driver_sql("PRAGMA quick_check")
            ).scalar_one() == "ok"
    finally:
        await test_engine.dispose()
