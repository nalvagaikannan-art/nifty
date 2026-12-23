"""Real PostgreSQL schema and paper-ledger persistence integration test.

GitHub Actions supplies an ephemeral PostgreSQL service. Local runs skip this
integration test unless POSTGRES_TEST_URL is explicitly configured.
"""
import asyncio
import os
import shutil
import subprocess
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import asyncpg
import pytest
from sqlalchemy.engine import make_url
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.database import Base
from app.db_lifecycle import initialize_database_schema
from app.models import DailySignalLedger, ForwardPaperOutcome, ShadowPaperOutcome  # register production tables
from app.services import forward_paper_outcomes as outcome_service


@pytest.mark.asyncio
async def test_postgres_schema_and_paper_ledger_survive_engine_restart():
    database_url = os.getenv("POSTGRES_TEST_URL")
    if not database_url:
        pytest.skip("POSTGRES_TEST_URL is not configured")

    ledger_key = f"qa-postgres-integration-{uuid.uuid4().hex}"
    engine = create_async_engine(database_url, pool_pre_ping=True)

    try:
        # Exercise the same schema initializer used by the application startup.
        await initialize_database_schema(engine, Base.metadata)

        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as session:
            row = DailySignalLedger(
                symbol="NIFTY",
                action="BUY CE",
                option_type="CE",
                strike=25000.0,
                spot=25000.0,
                signal_strength=60.0,
                confidence=60.0,
                lifecycle="CONFIRMED_CALL",
                confirmations=3,
                ledger_key=ledger_key,
                entry_snapshot={"paper_only": True, "actual_trade": False},
            )
            session.add(row)
            await session.commit()

        # Dispose all pooled connections and create a fresh engine to model
        # an application process restart while keeping the PostgreSQL service.
        await engine.dispose()
        engine = create_async_engine(database_url, pool_pre_ping=True)
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async with sessions() as session:
            persisted = await session.scalar(
                select(DailySignalLedger).where(
                    DailySignalLedger.ledger_key == ledger_key
                )
            )
            assert persisted is not None
            assert persisted.symbol == "NIFTY"
            assert persisted.action == "BUY CE"
            assert persisted.entry_snapshot == {
                "paper_only": True,
                "actual_trade": False,
            }

        # Exercise a real custom-format backup and restore into a brand-new
        # database. Credentials are passed through PGPASSWORD, never argv.
        pg_dump = shutil.which("pg_dump")
        pg_restore = shutil.which("pg_restore")
        assert pg_dump and pg_restore, "PostgreSQL client tools are required"

        parsed_url = make_url(database_url)
        restored_database = f"nifty_restore_{uuid.uuid4().hex[:16]}"
        admin = await asyncpg.connect(
            user=parsed_url.username,
            password=parsed_url.password,
            host=parsed_url.host,
            port=parsed_url.port or 5432,
            database="postgres",
        )
        restore_engine = None
        try:
            await admin.execute(f'CREATE DATABASE "{restored_database}"')
            with tempfile.TemporaryDirectory(prefix="nifty-pg-backup-") as tmp:
                backup_path = Path(tmp) / "paper-ledger.dump"
                env = os.environ.copy()
                if parsed_url.password:
                    env["PGPASSWORD"] = parsed_url.password
                common = [
                    "--host", parsed_url.host or "127.0.0.1",
                    "--port", str(parsed_url.port or 5432),
                    "--username", parsed_url.username or "",
                    "--no-password",
                ]
                subprocess.run(
                    [
                        pg_dump, *common, "--format=custom",
                        "--no-owner", "--no-privileges",
                        "--dbname", parsed_url.database,
                        "--file", str(backup_path),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    env=env,
                )
                assert backup_path.is_file() and backup_path.stat().st_size > 0

                subprocess.run(
                    [
                        pg_restore, *common, "--exit-on-error",
                        "--no-owner", "--no-privileges",
                        "--dbname", restored_database, str(backup_path),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    env=env,
                )

            restored_url = parsed_url.set(database=restored_database)
            restore_engine = create_async_engine(
                restored_url, pool_pre_ping=True
            )
            restore_sessions = async_sessionmaker(
                restore_engine, expire_on_commit=False
            )
            async with restore_sessions() as session:
                restored = await session.scalar(
                    select(DailySignalLedger).where(
                        DailySignalLedger.ledger_key == ledger_key
                    )
                )
                assert restored is not None
                assert restored.symbol == "NIFTY"
                assert restored.action == "BUY CE"
                assert restored.entry_snapshot == {
                    "paper_only": True,
                    "actual_trade": False,
                }
        finally:
            if restore_engine is not None:
                await restore_engine.dispose()
            await admin.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = $1 AND pid <> pg_backend_pid()",
                restored_database,
            )
            await admin.execute(f'DROP DATABASE IF EXISTS "{restored_database}"')
            await admin.close()

        async with sessions() as session:
            await session.execute(
                delete(DailySignalLedger).where(
                    DailySignalLedger.ledger_key == ledger_key
                )
            )
            await session.commit()
    finally:
        await engine.dispose()



@pytest.mark.asyncio
async def test_postgres_concurrent_duplicate_ledger_key_is_rejected():
    """A concurrent retry race must leave exactly one ledger row."""
    database_url = os.getenv("POSTGRES_TEST_URL")
    if not database_url:
        pytest.skip("POSTGRES_TEST_URL is not configured")

    ledger_key = f"qa-postgres-concurrent-{uuid.uuid4().hex}"
    engine = create_async_engine(database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def insert_same_key():
        async with sessions() as session:
            session.add(
                DailySignalLedger(
                    symbol="BANKNIFTY",
                    action="BUY PE",
                    option_type="PE",
                    strike=54000.0,
                    spot=54000.0,
                    signal_strength=61.0,
                    confidence=61.0,
                    lifecycle="CONFIRMED_PUT",
                    confirmations=3,
                    ledger_key=ledger_key,
                    entry_snapshot={"paper_only": True, "actual_trade": False},
                )
            )
            try:
                await session.commit()
                return "inserted"
            except IntegrityError:
                await session.rollback()
                return "duplicate_rejected"

    try:
        await initialize_database_schema(engine, Base.metadata)

        # Start both transactions together so PostgreSQL's unique index, not
        # application-side prechecks, arbitrates the duplicate-key race.
        outcomes = await asyncio.gather(insert_same_key(), insert_same_key())
        assert outcomes.count("inserted") == 1
        assert outcomes.count("duplicate_rejected") == 1

        async with sessions() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(DailySignalLedger)
                .where(DailySignalLedger.ledger_key == ledger_key)
            )
            assert count == 1
    finally:
        async with sessions() as session:
            await session.execute(
                delete(DailySignalLedger).where(
                    DailySignalLedger.ledger_key == ledger_key
                )
            )
            await session.commit()
        await engine.dispose()



@pytest.mark.asyncio
async def test_postgres_concurrent_forward_outcome_horizon_is_unique():
    """Concurrent retries may create one row per ledger/horizon only."""
    database_url = os.getenv("POSTGRES_TEST_URL")
    if not database_url:
        pytest.skip("POSTGRES_TEST_URL is not configured")

    ledger_key = f"qa-postgres-outcome-race-{uuid.uuid4().hex}"
    engine = create_async_engine(database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def insert_outcome(ledger_id, horizon):
        async with sessions() as session:
            session.add(
                ForwardPaperOutcome(
                    ledger_id=ledger_id,
                    symbol="SENSEX",
                    horizon_minutes=horizon,
                    event_timestamp=datetime(2026, 11, 23, 10, 0),
                    target_timestamp=datetime(
                        2026, 11, 23, 10, horizon
                    ),
                    status="pending",
                    details={"paper_only": True, "actual_trade": False},
                )
            )
            try:
                await session.commit()
                return "inserted"
            except IntegrityError:
                await session.rollback()
                return "duplicate_rejected"

    try:
        await initialize_database_schema(engine, Base.metadata)
        async with sessions() as session:
            ledger = DailySignalLedger(
                symbol="SENSEX",
                action="BUY PE",
                option_type="PE",
                strike=84000.0,
                spot=84000.0,
                signal_strength=59.0,
                confidence=59.0,
                lifecycle="CONFIRMED_PUT",
                confirmations=3,
                ledger_key=ledger_key,
                entry_snapshot={"paper_only": True, "actual_trade": False},
            )
            session.add(ledger)
            await session.commit()
            ledger_id = ledger.id

        same_horizon = await asyncio.gather(
            insert_outcome(ledger_id, 15),
            insert_outcome(ledger_id, 15),
        )
        assert same_horizon.count("inserted") == 1
        assert same_horizon.count("duplicate_rejected") == 1

        # A different horizon for the same source signal is valid.
        assert await insert_outcome(ledger_id, 30) == "inserted"

        async with sessions() as session:
            rows = (
                await session.scalars(
                    select(ForwardPaperOutcome).where(
                        ForwardPaperOutcome.ledger_id == ledger_id
                    )
                )
            ).all()
            assert sorted(row.horizon_minutes for row in rows) == [15, 30]
    finally:
        async with sessions() as session:
            await session.execute(
                delete(DailySignalLedger).where(
                    DailySignalLedger.ledger_key == ledger_key
                )
            )
            await session.commit()
        await engine.dispose()



@pytest.mark.asyncio
async def test_postgres_forward_outcome_foreign_key_cascade():
    """Forward paper outcomes must not outlive their source ledger row."""
    database_url = os.getenv("POSTGRES_TEST_URL")
    if not database_url:
        pytest.skip("POSTGRES_TEST_URL is not configured")

    ledger_key = f"qa-postgres-fk-{uuid.uuid4().hex}"
    engine = create_async_engine(database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    try:
        await initialize_database_schema(engine, Base.metadata)
        async with sessions() as session:
            ledger = DailySignalLedger(
                symbol="FINNIFTY",
                action="BUY CE",
                option_type="CE",
                strike=25000.0,
                spot=25000.0,
                signal_strength=58.0,
                confidence=58.0,
                lifecycle="CONFIRMED_CALL",
                confirmations=3,
                ledger_key=ledger_key,
                entry_snapshot={"paper_only": True, "actual_trade": False},
            )
            session.add(ledger)
            await session.flush()
            outcome = ForwardPaperOutcome(
                ledger_id=ledger.id,
                symbol="FINNIFTY",
                horizon_minutes=15,
                event_timestamp=datetime(2026, 11, 23, 9, 30),
                target_timestamp=datetime(2026, 11, 23, 9, 45),
                status="pending",
                details={"paper_only": True, "actual_trade": False},
            )
            session.add(outcome)
            await session.commit()
            outcome_id = outcome.id
            ledger_id = ledger.id

        async with sessions() as session:
            persisted = await session.get(ForwardPaperOutcome, outcome_id)
            assert persisted is not None
            assert persisted.ledger_id == ledger_id
            assert persisted.details == {
                "paper_only": True,
                "actual_trade": False,
            }

        # The database-level ON DELETE CASCADE must remove dependent outcomes.
        async with sessions() as session:
            await session.execute(
                delete(DailySignalLedger).where(
                    DailySignalLedger.id == ledger_id
                )
            )
            await session.commit()

        async with sessions() as session:
            orphan = await session.get(ForwardPaperOutcome, outcome_id)
            assert orphan is None
    finally:
        async with sessions() as session:
            await session.execute(
                delete(DailySignalLedger).where(
                    DailySignalLedger.ledger_key == ledger_key
                )
            )
            await session.commit()
        await engine.dispose()

@pytest.mark.asyncio
async def test_postgres_scheduler_waits_for_source_row_lock(monkeypatch):
    """Both concurrent graders must wait on a real PostgreSQL row lock."""
    database_url = os.getenv("POSTGRES_TEST_URL")
    if not database_url:
        pytest.skip("POSTGRES_TEST_URL is not configured")

    ledger_key = f"qa-postgres-deterministic-lock-{uuid.uuid4().hex}"
    event_ts = datetime(2026, 12, 4, 4, 0)  # 09:30 IST, UTC-naive
    run_at = event_ts + timedelta(minutes=1)
    app_name = f"qa_sched_lock_{uuid.uuid4().hex[:16]}"
    admin_name = f"{app_name}_admin"

    engine = create_async_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={"server_settings": {"application_name": app_name}},
    )
    holder_engine = create_async_engine(database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    holder_sessions = async_sessionmaker(holder_engine, expire_on_commit=False)

    monkeypatch.setattr(outcome_service, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(outcome_service, "_eligible", lambda row: True)

    admin = None
    holder_session = None
    tasks = []
    ledger_created = False

    try:
        await initialize_database_schema(engine, Base.metadata)

        async with sessions() as session:
            session.add(
                DailySignalLedger(
                    timestamp=event_ts,
                    symbol="NIFTY",
                    action="BUY CE",
                    option_type="CE",
                    strike=25000.0,
                    expiry="31DEC2026",
                    spot=25000.0,
                    signal_strength=60.0,
                    confidence=60.0,
                    lifecycle="CONFIRMED_CALL",
                    confirmations=3,
                    ledger_key=ledger_key,
                    entry_snapshot={"paper_only": True, "actual_trade": False},
                )
            )
            await session.commit()
            ledger_created = True

        # Hold the source row lock in a separate PostgreSQL connection.
        holder_session = holder_sessions()
        locked_id = await holder_session.scalar(
            select(DailySignalLedger.id)
            .where(DailySignalLedger.ledger_key == ledger_key)
            .with_for_update()
        )
        assert locked_id is not None

        from sqlalchemy.engine import make_url
        parsed_url = make_url(database_url)
        admin = await asyncpg.connect(
            user=parsed_url.username,
            password=parsed_url.password,
            host=parsed_url.host,
            port=parsed_url.port or 5432,
            database=parsed_url.database,
            server_settings={"application_name": admin_name},
        )

        tasks = [
            asyncio.create_task(
                outcome_service.process_forward_paper_outcomes(now=run_at)
            ),
            asyncio.create_task(
                outcome_service.process_forward_paper_outcomes(now=run_at)
            ),
        ]

        async def wait_for_one_lock_waiter():
            loop = asyncio.get_running_loop()
            deadline = loop.time() + 10
            last_count = 0

            while loop.time() < deadline:
                last_count = await admin.fetchval(
                    """
                    SELECT count(*)
                    FROM pg_stat_activity
                    WHERE application_name = $1
                      AND datname = current_database()
                      AND state = 'active'
                      AND wait_event_type = 'Lock'
                    """,
                    app_name,
                )
                if last_count >= 1:
                    return last_count
                await asyncio.sleep(0.05)

            raise AssertionError(
                "The lock-owning scheduler did not reach the held source-row lock; "
                f"observed waiters={last_count}"
            )

        await asyncio.wait_for(wait_for_one_lock_waiter(), timeout=11)

        # Releasing this transaction allows both scheduler runs to proceed.
        await holder_session.commit()

        first, second = await asyncio.wait_for(
            asyncio.gather(*tasks),
            timeout=20,
        )

        assert first["scheduler_lock_skipped"] != second["scheduler_lock_skipped"]
        active = second if first["scheduler_lock_skipped"] else first
        skipped = first if first["scheduler_lock_skipped"] else second
        assert active["ledger_rows_seen"] == 1
        assert active["outcome_rows_created"] == 5
        assert skipped["ledger_rows_seen"] == 0
        assert skipped["outcome_rows_created"] == 0

        async with sessions() as session:
            rows = (
                await session.scalars(
                    select(ForwardPaperOutcome)
                    .join(
                        DailySignalLedger,
                        DailySignalLedger.id == ForwardPaperOutcome.ledger_id,
                    )
                    .where(DailySignalLedger.ledger_key == ledger_key)
                    .order_by(ForwardPaperOutcome.horizon_minutes)
                )
            ).all()

        assert [row.horizon_minutes for row in rows] == [5, 10, 15, 30, 60]
        assert all(row.status == "pending" for row in rows)

    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        if holder_session is not None:
            if holder_session.in_transaction():
                await holder_session.rollback()
            await holder_session.close()

        if admin is not None:
            await admin.close()

        try:
            if ledger_created:
                async with sessions() as session:
                    await session.execute(
                        delete(DailySignalLedger).where(
                            DailySignalLedger.ledger_key == ledger_key
                        )
                    )
                    await session.commit()
        finally:
            await holder_engine.dispose()
            await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_candidate_workers_skip_rows_locked_by_another_worker(monkeypatch):
    """A second grader must skip the first worker's locked pending batch."""
    database_url = os.getenv("POSTGRES_TEST_URL")
    if not database_url:
        pytest.skip("POSTGRES_TEST_URL is not configured")

    from app.models import CandidateForwardOutcome, OpportunityLedger
    from app.services import candidate_forward_outcomes as candidate_service

    event_key = f"qa-postgres-candidate-lock-{uuid.uuid4().hex}"
    event_ts = datetime(2026, 12, 1, 4, 0)  # UTC-naive
    engine = create_async_engine(database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(candidate_service, "AsyncSessionLocal", sessions)

    started_grading = asyncio.Event()
    release_grading = asyncio.Event()
    opportunity_id = None
    first_task = None

    async def hold_grade_until_released(db, outcome, now):
        started_grading.set()
        await release_grading.wait()
        outcome.status = "matured"
        outcome.status_reason = "PostgreSQL concurrency test"
        outcome.last_evaluated_at = now
        return True

    try:
        await initialize_database_schema(engine, Base.metadata)
        async with sessions() as session:
            opportunity = OpportunityLedger(
                event_key=event_key,
                timestamp=event_ts,
                exchange="NSE",
                segment="NFO",
                symbol="NIFTY",
                direction="UP",
                opportunity_action="BUY CE",
                quality_score=60.0,
                confidence=60.0,
                lifecycle="CONFIRMED",
                risk_status="APPROVED",
                evidence={"paper_only": True, "actual_trade": False},
            )
            session.add(opportunity)
            await session.flush()
            opportunity_id = opportunity.id
            for horizon in (5, 10, 15, 30, 60):
                session.add(
                    CandidateForwardOutcome(
                        opportunity_id=opportunity_id,
                        symbol="NIFTY",
                        action="BUY CE",
                        horizon_minutes=horizon,
                        event_timestamp=event_ts,
                        target_timestamp=event_ts + timedelta(minutes=horizon),
                        status="pending",
                        details={"paper_only": True, "actual_trade": False},
                    )
                )
            await session.commit()

        original_stmt = candidate_service._locked_pending_outcomes_stmt
        monkeypatch.setattr(
            candidate_service,
            "_locked_pending_outcomes_stmt",
            lambda: original_stmt().where(
                CandidateForwardOutcome.opportunity_id == opportunity_id
            ),
        )
        monkeypatch.setattr(
            candidate_service, "_grade_outcome", hold_grade_until_released
        )

        run_at = event_ts + timedelta(days=1)
        first_task = asyncio.create_task(
            candidate_service.process_candidate_forward_outcomes(now=run_at)
        )
        await asyncio.wait_for(started_grading.wait(), timeout=10)

        # The first worker holds row locks for its selected batch. SKIP LOCKED
        # must make the second worker return without grading those same rows.
        second_stats = await asyncio.wait_for(
            candidate_service.process_candidate_forward_outcomes(now=run_at),
            timeout=10,
        )
        assert second_stats["outcomes_graded"] == 0
        # Phase 1 commits its read-only candidate scan transaction even when
        # every horizon already exists; no grading transaction is committed.
        assert second_stats["transactions_committed"] == 1

        release_grading.set()
        first_stats = await asyncio.wait_for(first_task, timeout=15)
        assert first_stats["outcomes_graded"] == 5

        async with sessions() as session:
            rows = (
                await session.scalars(
                    select(CandidateForwardOutcome)
                    .where(
                        CandidateForwardOutcome.opportunity_id == opportunity_id
                    )
                    .order_by(CandidateForwardOutcome.horizon_minutes)
                )
            ).all()
        assert [row.horizon_minutes for row in rows] == [5, 10, 15, 30, 60]
        assert all(row.status == "matured" for row in rows)
    finally:
        release_grading.set()
        if first_task is not None and not first_task.done():
            first_task.cancel()
            await asyncio.gather(first_task, return_exceptions=True)
        if opportunity_id is not None:
            async with sessions() as session:
                await session.execute(
                    delete(OpportunityLedger).where(
                        OpportunityLedger.id == opportunity_id
                    )
                )
                await session.commit()
        await engine.dispose()

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("processor_name", "outcome_model", "eligibility_name"),
    [
        ("process_forward_paper_outcomes", ForwardPaperOutcome, "_eligible"),
        ("process_shadow_paper_outcomes", ShadowPaperOutcome, "_shadow_eligible"),
    ],
)
async def test_postgres_forward_and_shadow_workers_use_run_wide_advisory_lock(
    monkeypatch, processor_name, outcome_model, eligibility_name
):
    """A second worker must skip while the first owns the whole scheduler pass."""
    database_url = os.getenv("POSTGRES_TEST_URL")
    if not database_url:
        pytest.skip("POSTGRES_TEST_URL is not configured")

    event_ts = datetime(2026, 12, 4, 4, 0)  # 09:30 IST, UTC-naive
    ledger_key = f"qa-postgres-outcome-worker-lock-{uuid.uuid4().hex}"
    engine = create_async_engine(database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(outcome_service, "AsyncSessionLocal", sessions)
    monkeypatch.setattr(outcome_service, eligibility_name, lambda row: True)

    started_grading = asyncio.Event()
    release_grading = asyncio.Event()
    first_task = None
    ledger_created = False

    async def hold_grade(session, ledger_row, outcome, event_ts, target_ts,
                         close_utc, now_utc, sample_end,
                         entry_classification="FRESH_ENTRY_ALLOWED"):
        started_grading.set()
        await release_grading.wait()
        outcome.status = "matured"
        outcome.status_reason = "PostgreSQL worker-lock integration test"
        outcome.last_evaluated_at = now_utc
        outcome.details = {"actual_trade": False, "paper_only": True}
        return "matured"

    monkeypatch.setattr(outcome_service, "_grade_matured_horizon", hold_grade)
    processor = getattr(outcome_service, processor_name)
    run_at = event_ts + timedelta(hours=3)

    try:
        await initialize_database_schema(engine, Base.metadata)
        async with sessions() as session:
            session.add(
                DailySignalLedger(
                    timestamp=event_ts,
                    symbol="NIFTY",
                    action="BUY CE",
                    option_type="CE",
                    strike=25000.0,
                    expiry="31DEC2026",
                    spot=25000.0,
                    signal_strength=60.0,
                    confidence=60.0,
                    lifecycle="CONFIRMED_CALL",
                    confirmations=3,
                    ledger_key=ledger_key,
                    entry_snapshot={"paper_only": True, "actual_trade": False},
                )
            )
            await session.commit()
            ledger_created = True

        first_task = asyncio.create_task(processor(now=run_at))
        await asyncio.wait_for(started_grading.wait(), timeout=10)

        second_stats = await asyncio.wait_for(processor(now=run_at), timeout=10)
        assert second_stats["scheduler_lock_skipped"] is True
        assert second_stats["ledger_rows_seen"] == 0
        assert second_stats["outcome_rows_created"] == 0
        assert second_stats["transactions_committed"] == 0

        release_grading.set()
        first_stats = await asyncio.wait_for(first_task, timeout=15)
        assert first_stats["scheduler_lock_skipped"] is False
        assert first_stats["outcome_rows_created"] == 5
        assert first_stats["matured_rows"] == 5

        async with sessions() as session:
            rows = (
                await session.scalars(
                    select(outcome_model)
                    .join(
                        DailySignalLedger,
                        DailySignalLedger.id == outcome_model.ledger_id,
                    )
                    .where(DailySignalLedger.ledger_key == ledger_key)
                    .order_by(outcome_model.horizon_minutes)
                )
            ).all()
        assert [row.horizon_minutes for row in rows] == [5, 10, 15, 30, 60]
        assert all(row.status == "matured" for row in rows)
    finally:
        release_grading.set()
        if first_task is not None and not first_task.done():
            first_task.cancel()
            await asyncio.gather(first_task, return_exceptions=True)
        if ledger_created:
            async with sessions() as session:
                await session.execute(
                    delete(DailySignalLedger).where(
                        DailySignalLedger.ledger_key == ledger_key
                    )
                )
                await session.commit()
        await engine.dispose()
