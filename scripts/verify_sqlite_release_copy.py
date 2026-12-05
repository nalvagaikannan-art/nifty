#!/usr/bin/env python3
"""Offline, non-destructive SQLite schema rehearsal for a NIFTY release candidate.

The supplied backup is opened read-only. SQLite's backup API creates a separate
working clone; the candidate initializer is run only against that clone.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path


CRITICAL_TABLES = (
    "daily_signal_ledger",
    "forward_paper_outcomes",
    "shadow_paper_outcomes",
    "signal_history",
    "intraday_ohlc",
)
NEW_TABLES = (
    "shadow_paper_outcomes",
    "daily_closing_reports",
    "futures_candles",
    "opportunity_ledger",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def open_readonly(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def quick_check(conn: sqlite3.Connection, label: str) -> None:
    rows = conn.execute("PRAGMA quick_check").fetchall()
    if rows != [("ok",)]:
        raise RuntimeError(f"{label} PRAGMA quick_check failed: {rows[:20]}")


def user_schema(conn: sqlite3.Connection) -> dict:
    objects = conn.execute(
        """
        SELECT type, name, tbl_name, sql
        FROM sqlite_master
        WHERE type IN ('table', 'index', 'view', 'trigger')
          AND name NOT LIKE 'sqlite_%'
        ORDER BY type, name
        """
    ).fetchall()
    tables = {}
    for (name,) in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ):
        columns = conn.execute(f'PRAGMA table_info("{name.replace(chr(34), chr(34)*2)}")').fetchall()
        tables[name] = [tuple(row) for row in columns]
    return {"objects": [tuple(row) for row in objects], "columns": tables}


def row_counts(conn: sqlite3.Connection) -> dict:
    result = {}
    existing = {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    missing = [name for name in CRITICAL_TABLES if name not in existing]
    if missing:
        raise RuntimeError(f"Required production tables are missing: {missing}")
    for name in CRITICAL_TABLES:
        result[name] = conn.execute(
            f'SELECT COUNT(*) FROM "{name}"'
        ).fetchone()[0]
    return result


def check_unique_ledger_key(conn: sqlite3.Connection) -> None:
    columns = {
        row[1] for row in conn.execute(
            'PRAGMA table_info("daily_signal_ledger")'
        )
    }
    if "ledger_key" not in columns:
        raise RuntimeError("daily_signal_ledger.ledger_key is missing")
    duplicate = conn.execute(
        """
        SELECT ledger_key, COUNT(*) AS n
        FROM daily_signal_ledger
        GROUP BY ledger_key
        HAVING COUNT(*) > 1
        LIMIT 1
        """
    ).fetchone()
    if duplicate:
        raise RuntimeError(f"Duplicate daily_signal_ledger.ledger_key detected: {duplicate!r}")


async def run_candidate_initializer(clone_path: Path) -> tuple[list[str], dict]:
    # These must be set before importing any application module/settings.
    os.environ["DATABASE_URL"] = ""
    os.environ["SQLITE_DB_PATH"] = str(clone_path.resolve())
    os.environ["ENV"] = "release_rehearsal"
    os.environ["HISTORY_COLLECTOR_INTERVAL_MINUTES"] = "0"
    os.environ["GEMINI_API_KEY"] = ""
    os.environ["OPENAI_API_KEY"] = ""
    os.environ["DEEPSEEK_API_KEY"] = ""
    os.environ["ANGEL_API_KEY"] = ""
    os.environ["ANGEL_CLIENT_ID"] = ""
    os.environ["ANGEL_PASSWORD"] = ""
    os.environ["ANGEL_TOTP_SECRET"] = ""
    os.environ["KITE_API_KEY"] = ""
    os.environ["KITE_API_SECRET"] = ""
    os.environ["KITE_ACCESS_TOKEN"] = ""

    # Import the same application startup registration path used by the test.
    import app.main  # noqa: F401
    from app.database import Base, engine
    from app.db_lifecycle import initialize_database_schema

    try:
        await initialize_database_schema(engine, Base.metadata)
        expected_indexes = {}
        for table_name in NEW_TABLES:
            table = Base.metadata.tables.get(table_name)
            if table is None:
                raise RuntimeError(f"Candidate ORM metadata does not define {table_name}")
            expected_indexes[table_name] = sorted(
                index.name for index in table.indexes if index.name
            )
        return list(NEW_TABLES), expected_indexes
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rehearse candidate SQLite startup schema on a separate clone; source backup stays read-only."
    )
    parser.add_argument("backup", type=Path, help="Path to the verified production SQLite backup")
    parser.add_argument(
        "--work-dir", type=Path, required=True,
        help="Directory with enough free space for a full temporary database clone",
    )
    args = parser.parse_args()

    source = args.backup.expanduser().resolve()
    work_dir = args.work_dir.expanduser().resolve()
    if not source.is_file():
        parser.error(f"Backup file does not exist: {source}")
    work_dir.mkdir(parents=True, exist_ok=True)
    source_size = source.stat().st_size
    required_free = int(source_size * 1.25) + 512 * 1024 * 1024
    free = shutil.disk_usage(work_dir).free
    if free < required_free:
        parser.error(
            f"Insufficient free space in {work_dir}: {free:,} bytes available; "
            f"at least {required_free:,} bytes required"
        )

    wal_path = Path(str(source) + "-wal")
    if wal_path.exists() and wal_path.stat().st_size:
        parser.error(
            f"Backup has a non-empty WAL sidecar ({wal_path}). Use a consistent, "
            "checkpointed backup set or create a SQLite backup first; do not ignore the WAL."
        )

    source_hash_before = sha256_file(source)
    temp_context = tempfile.TemporaryDirectory(
        prefix="nifty_sqlite_release_rehearsal_", dir=work_dir
    )
    temp = Path(temp_context.name)
    clone = temp / "candidate_rehearsal.sqlite3"
    try:
        source_conn = open_readonly(source)
        try:
            quick_check(source_conn, "source backup")
            before_counts = row_counts(source_conn)
            check_unique_ledger_key(source_conn)
            before_schema = user_schema(source_conn)
            target_conn = sqlite3.connect(clone)
            try:
                source_conn.backup(target_conn, pages=2048, sleep=0.05)
            finally:
                target_conn.close()
        finally:
            source_conn.close()

        clone_hash_before = sha256_file(clone)
        clone_conn = open_readonly(clone)
        try:
            quick_check(clone_conn, "working clone")
            if row_counts(clone_conn) != before_counts:
                raise RuntimeError("Critical table row counts changed during SQLite backup")
            if user_schema(clone_conn) != before_schema:
                raise RuntimeError("Schema differs between source backup and working clone")
        finally:
            clone_conn.close()

        new_tables, expected_indexes = asyncio.run(run_candidate_initializer(clone))
        after_conn = open_readonly(clone)
        try:
        quick_check(after_conn, "post-initializer clone")
        after_counts = row_counts(after_conn)
        if after_counts != before_counts:
            raise RuntimeError(
                f"Critical row counts changed: before={before_counts}, after={after_counts}"
            )
        after_schema = user_schema(after_conn)
        # Existing objects and column definitions must remain byte-for-byte identical.
        before_objects = before_schema["objects"]
        before_columns = before_schema["columns"]
        after_objects = after_schema["objects"]
        after_columns = after_schema["columns"]
        for name, columns in before_columns.items():
            if after_columns.get(name) != columns:
                raise RuntimeError(f"Existing table columns changed: {name}")
        after_object_set = set(after_objects)
        missing_existing = [obj for obj in before_objects if obj not in after_object_set]
        if missing_existing:
            raise RuntimeError(f"Existing schema objects disappeared: {missing_existing[:20]}")

        tables_now = {
            row[0] for row in after_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        missing_new = sorted(set(new_tables) - tables_now)
        if missing_new:
            raise RuntimeError(f"Candidate tables were not created: {missing_new}")

        index_names = {
            row[0] for row in after_conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        missing_indexes = {
            table: [name for name in names if name not in index_names]
            for table, names in expected_indexes.items()
        }
        missing_indexes = {k: v for k, v in missing_indexes.items() if v}
        if missing_indexes:
            raise RuntimeError(f"Candidate indexes missing after initialization: {missing_indexes}")
            check_unique_ledger_key(after_conn)
        finally:
            after_conn.close()

        source_hash_after = sha256_file(source)
        if source_hash_after != source_hash_before:
            raise RuntimeError("Source backup SHA-256 changed during rehearsal; investigate source access")

        print(json.dumps({
        "status": "PASS",
        "source_backup": str(source),
        "source_sha256_before_and_after": source_hash_before,
        "source_bytes": source_size,
        "working_clone_sha256_before_schema_init": clone_hash_before,
        "critical_row_counts_before_and_after": before_counts,
        "new_tables_verified": sorted(new_tables),
        "new_table_indexes_verified": expected_indexes,
        "existing_schema_objects_preserved": len(before_schema["objects"]),
        "existing_table_column_definitions_preserved": len(before_schema["columns"]),
        "source_backup_modified": False,
        "production_host_or_service_accessed": False,
        "note": "This is an offline rehearsal against the supplied backup copy, not live-provider or deployment approval."
        }, indent=2))
        return 0
    finally:
        temp_context.cleanup()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"REHEARSAL FAILED: {exc}", file=sys.stderr)
        raise
