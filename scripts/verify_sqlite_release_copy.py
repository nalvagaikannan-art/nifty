#!/usr/bin/env python3
"""Offline, non-destructive SQLite schema rehearsal for a NIFTY release candidate.

The source backup is opened read-only. SQLite creates a separate working clone;
the candidate startup initializer is run only against that clone.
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
    result = conn.execute("PRAGMA quick_check").fetchall()
    if result != [("ok",)]:
        raise RuntimeError(f"{label} PRAGMA quick_check failed: {result[:20]}")


def schema_snapshot(conn: sqlite3.Connection) -> dict:
    objects = conn.execute(
        """
        SELECT type, name, tbl_name, sql
        FROM sqlite_master
        WHERE type IN ('table', 'index', 'view', 'trigger')
          AND name NOT LIKE 'sqlite_%'
        ORDER BY type, name
        """
    ).fetchall()
    columns = {}
    names = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    for (name,) in names:
        quoted = name.replace('"', '""')
        columns[name] = [
            tuple(row) for row in conn.execute(f'PRAGMA table_info("{quoted}")')
        ]
    return {"objects": [tuple(row) for row in objects], "columns": columns}


def critical_row_counts(conn: sqlite3.Connection) -> dict:
    tables = {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    missing = [name for name in CRITICAL_TABLES if name not in tables]
    if missing:
        raise RuntimeError(f"Required production tables are missing: {missing}")
    return {
        name: conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        for name in CRITICAL_TABLES
    }


def check_ledger_key_unique(conn: sqlite3.Connection) -> None:
    columns = {
        row[1] for row in conn.execute('PRAGMA table_info("daily_signal_ledger")')
    }
    if "ledger_key" not in columns:
        raise RuntimeError("daily_signal_ledger.ledger_key is missing")
    duplicate = conn.execute(
        """
        SELECT ledger_key, COUNT(*) FROM daily_signal_ledger
        GROUP BY ledger_key HAVING COUNT(*) > 1 LIMIT 1
        """
    ).fetchone()
    if duplicate:
        raise RuntimeError(f"Duplicate daily_signal_ledger.ledger_key: {duplicate!r}")


async def initialize_candidate_schema(clone_path: Path) -> dict:
    # Set these before importing any application module/settings.
    os.environ.update({
        "DATABASE_URL": "",
        "SQLITE_DB_PATH": str(clone_path.resolve()),
        "ENV": "release_rehearsal",
        "HISTORY_COLLECTOR_INTERVAL_MINUTES": "0",
        "GEMINI_API_KEY": "",
        "OPENAI_API_KEY": "",
        "DEEPSEEK_API_KEY": "",
        "ANGEL_API_KEY": "",
        "ANGEL_CLIENT_ID": "",
        "ANGEL_PASSWORD": "",
        "ANGEL_TOTP_SECRET": "",
        "KITE_API_KEY": "",
        "KITE_API_SECRET": "",
        "KITE_ACCESS_TOKEN": "",
    })

    # Match the application's actual startup model-registration path.
    import app.main  # noqa: F401
    from app.database import Base, engine
    from app.db_lifecycle import initialize_database_schema

    try:
        await initialize_database_schema(engine, Base.metadata)
        indexes = {}
        for table_name in NEW_TABLES:
            table = Base.metadata.tables.get(table_name)
            if table is None:
                raise RuntimeError(f"Candidate ORM metadata does not define {table_name}")
            indexes[table_name] = sorted(
                index.name for index in table.indexes if index.name
            )
        return indexes
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rehearse candidate SQLite startup schema on a temporary clone; source backup remains read-only."
    )
    parser.add_argument("backup", type=Path, help="Verified production SQLite backup path")
    parser.add_argument("--work-dir", type=Path, required=True,
                        help="Temporary workspace with sufficient free disk space")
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
            f"Insufficient free space: {free:,} bytes available; "
            f"at least {required_free:,} bytes required"
        )

    wal_path = Path(str(source) + "-wal")
    if wal_path.exists() and wal_path.stat().st_size:
        parser.error(
            f"Non-empty WAL sidecar found: {wal_path}. Use a consistent, "
            "checkpointed backup set; do not ignore the WAL."
        )

    source_hash_before = sha256_file(source)
    temp_context = tempfile.TemporaryDirectory(
        prefix="nifty_sqlite_release_rehearsal_", dir=work_dir
    )
    clone = Path(temp_context.name) / "candidate_rehearsal.sqlite3"

    try:
        source_conn = open_readonly(source)
        try:
            quick_check(source_conn, "source backup")
            before_counts = critical_row_counts(source_conn)
            check_ledger_key_unique(source_conn)
            before_schema = schema_snapshot(source_conn)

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
            if critical_row_counts(clone_conn) != before_counts:
                raise RuntimeError("Critical row counts changed during backup cloning")
            if schema_snapshot(clone_conn) != before_schema:
                raise RuntimeError("Source and working-clone schemas differ")
        finally:
            clone_conn.close()

        expected_indexes = asyncio.run(initialize_candidate_schema(clone))

        after_conn = open_readonly(clone)
        try:
            quick_check(after_conn, "post-initializer clone")
            after_counts = critical_row_counts(after_conn)
            if after_counts != before_counts:
                raise RuntimeError(
                    f"Critical row counts changed: before={before_counts}, after={after_counts}"
                )

            after_schema = schema_snapshot(after_conn)
            for table, columns in before_schema["columns"].items():
                if after_schema["columns"].get(table) != columns:
                    raise RuntimeError(f"Existing table columns changed: {table}")

            after_objects = set(after_schema["objects"])
            missing_objects = [
                item for item in before_schema["objects"] if item not in after_objects
            ]
            if missing_objects:
                raise RuntimeError(
                    f"Existing schema objects disappeared: {missing_objects[:20]}"
                )

            tables_now = {
                row[0] for row in after_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            missing_tables = sorted(set(NEW_TABLES) - tables_now)
            if missing_tables:
                raise RuntimeError(f"Candidate tables not created: {missing_tables}")

            indexes_now = {
                row[0] for row in after_conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                )
            }
            missing_indexes = {
                table: [name for name in names if name not in indexes_now]
                for table, names in expected_indexes.items()
            }
            missing_indexes = {k: v for k, v in missing_indexes.items() if v}
            if missing_indexes:
                raise RuntimeError(f"Candidate indexes missing: {missing_indexes}")

            check_ledger_key_unique(after_conn)
        finally:
            after_conn.close()

        source_hash_after = sha256_file(source)
        if source_hash_after != source_hash_before:
            raise RuntimeError("Source backup SHA-256 changed during rehearsal")

        print(json.dumps({
            "status": "PASS",
            "source_backup": str(source),
            "source_sha256_before_and_after": source_hash_before,
            "source_bytes": source_size,
            "working_clone_sha256_before_schema_init": clone_hash_before,
            "critical_row_counts_before_and_after": before_counts,
            "new_tables_verified": sorted(NEW_TABLES),
            "new_table_indexes_verified": expected_indexes,
            "existing_schema_objects_preserved": len(before_schema["objects"]),
            "existing_table_column_definitions_preserved": len(before_schema["columns"]),
            "source_backup_modified": False,
            "production_host_or_service_accessed": False,
            "note": "Offline backup rehearsal only; this does not validate live providers or authorize deployment.",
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
