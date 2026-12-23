import sqlite3
from types import SimpleNamespace

import app.database as database


class _FakeConnection:
    def __init__(self, dialect="sqlite"):
        self.info = {}
        self.dialect = SimpleNamespace(name=dialect)


def test_sqlite_transaction_diagnostics_log_only_slow_transactions(monkeypatch, caplog):
    ticks = iter((10.0, 11.25))
    monkeypatch.setattr(database.time, "monotonic", lambda: next(ticks))
    connection = _FakeConnection()

    with caplog.at_level("WARNING", logger="app.database"):
        database._record_transaction_start(connection)
        database._record_transaction_end(connection)

    assert "sqlite_slow_transaction duration_ms=1250.0" in caplog.text
    assert database._DB_TRANSACTION_STARTED_AT not in connection.info


def test_sqlite_transaction_diagnostics_ignore_fast_transactions(monkeypatch, caplog):
    ticks = iter((10.0, 10.2))
    monkeypatch.setattr(database.time, "monotonic", lambda: next(ticks))
    connection = _FakeConnection()

    with caplog.at_level("WARNING", logger="app.database"):
        database._record_transaction_start(connection)
        database._record_transaction_end(connection)

    assert "sqlite_slow_transaction" not in caplog.text


def test_sqlite_lock_errors_are_logged_without_sql_or_parameters(caplog):
    error = sqlite3.OperationalError("database is locked")
    context = SimpleNamespace(
        connection=_FakeConnection(),
        original_exception=error,
    )

    with caplog.at_level("ERROR", logger="app.database"):
        database._log_sqlite_lock_error(context)

    assert "sqlite_database_locked error_type=OperationalError" in caplog.text
    assert "database is locked" not in caplog.text
    assert "SELECT" not in caplog.text


def test_non_sqlite_transaction_diagnostics_are_ignored(monkeypatch, caplog):
    ticks = iter((10.0, 12.0))
    monkeypatch.setattr(database.time, "monotonic", lambda: next(ticks))
    connection = _FakeConnection(dialect="postgresql")

    with caplog.at_level("WARNING", logger="app.database"):
        database._record_transaction_start(connection)
        database._record_transaction_end(connection)
        database._log_sqlite_lock_error(
            SimpleNamespace(
                connection=connection,
                original_exception=sqlite3.OperationalError("database is locked"),
            )
        )

    assert "sqlite_slow_transaction" not in caplog.text
    assert "sqlite_database_locked" not in caplog.text
