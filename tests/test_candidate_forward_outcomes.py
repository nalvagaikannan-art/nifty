from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.dialects import postgresql

from app.database import Base
from app.models import (
    CandidateForwardOutcome,
    MarketData,
    OpportunityLedger,
    OptionQuoteHistory,
)
from app.services import candidate_forward_outcomes as candidate_outcomes


@pytest.fixture
async def candidate_session(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(candidate_outcomes, "AsyncSessionLocal", factory)
    yield factory
    await engine.dispose()


def _event_time():
    # 10:00 IST, within the NSE derivatives session.
    return datetime(2026, 12, 16, 4, 30, tzinfo=timezone.utc).replace(
        tzinfo=None
    )


async def _add_candidate(
    session,
    *,
    action="BUY CE",
    evidence=None,
    reference_price=25000.0,
    timestamp=None,
):
    event_ts = timestamp or _event_time()
    row = OpportunityLedger(
        event_key=f"test:{action}:{event_ts.isoformat()}",
        timestamp=event_ts,
        exchange="NSE",
        segment="FNO",
        symbol="NIFTY",
        instrument_type="INDEX",
        direction="CALL" if action.endswith("CE") else (
            "PUT" if action.endswith("PE") else "NONE"
        ),
        opportunity_action=action,
        quality_score=70,
        confidence=65,
        reference_price=reference_price,
        expiry="31DEC2026",
        strike=25000.0 if action != "WAIT" else None,
        option_type="CE" if action.endswith("CE") else None,
        lifecycle="WATCH",
        risk_status="UNASSESSED",
        evidence=evidence or {},
    )
    session.add(row)
    await session.flush()
    return row


def _contract(action="BUY CE", source="angel_one_websocket"):
    return {
        "symbol": "NIFTY",
        "strike": 25000.0,
        "type": "CE" if action.endswith("CE") else "PE",
        "expiry": "31DEC2026",
        "ltp": 100.0,
        "bid": 99.0,
        "ask": 101.0,
        "price_source": source,
        "lot_size": 65,
    }


async def _add_quote(
    session,
    *,
    stamp,
    source="angel_one_websocket",
    bid=109.0,
    ask=111.0,
):
    session.add(
        OptionQuoteHistory(
            recorded_at=stamp,
            symbol="NIFTY",
            expiry="31DEC2026",
            strike=25000.0,
            option_type="CE",
            last_price=110.0,
            bid=bid,
            ask=ask,
            quote_source=source,
        )
    )
    await session.flush()


@pytest.mark.asyncio
async def test_buy_ce_uses_ask_entry_and_bid_exit(candidate_session):
    event_ts = _event_time()
    async with candidate_session() as db:
        await _add_candidate(
            db,
            action="BUY CE",
            evidence={"candidate_contract": _contract("BUY CE")},
        )
        await _add_quote(
            db,
            stamp=event_ts + timedelta(minutes=5),
            bid=109.0,
            ask=111.0,
        )
        await db.commit()

    stats = await candidate_outcomes.process_candidate_forward_outcomes(
        now=event_ts + timedelta(minutes=16)
    )

    assert stats["outcomes_created"] == 5
    async with candidate_session() as db:
        outcome = (
            await db.execute(
                select(CandidateForwardOutcome).where(
                    CandidateForwardOutcome.horizon_minutes == 5
                )
            )
        ).scalar_one()

    assert outcome.status == "matured"
    assert outcome.execution_aware_return_pct == pytest.approx(
        (109.0 - 101.0) / 101.0 * 100.0
    )
    assert outcome.execution_aware_pnl_per_lot == pytest.approx(520.0)


@pytest.mark.asyncio
async def test_sell_ce_uses_bid_entry_and_ask_exit(candidate_session):
    event_ts = _event_time()
    contract = _contract("SELL CE")
    async with candidate_session() as db:
        await _add_candidate(
            db,
            action="SELL CE",
            evidence={"candidate_contract": contract},
        )
        await _add_quote(
            db,
            stamp=event_ts + timedelta(minutes=5),
            bid=89.0,
            ask=91.0,
        )
        await db.commit()

    await candidate_outcomes.process_candidate_forward_outcomes(
        now=event_ts + timedelta(minutes=16)
    )

    async with candidate_session() as db:
        outcome = (
            await db.execute(
                select(CandidateForwardOutcome).where(
                    CandidateForwardOutcome.horizon_minutes == 5
                )
            )
        ).scalar_one()

    assert outcome.status == "matured"
    assert outcome.execution_aware_return_pct == pytest.approx(
        (99.0 - 91.0) / 99.0 * 100.0
    )
    assert outcome.execution_aware_pnl_per_lot == pytest.approx(520.0)


@pytest.mark.asyncio
async def test_wait_is_spot_only_and_never_option_win_loss(candidate_session):
    event_ts = _event_time()
    async with candidate_session() as db:
        await _add_candidate(
            db,
            action="WAIT",
            reference_price=25000.0,
        )
        db.add(
            MarketData(
                symbol="NIFTY",
                price=25050.0,
                timestamp=event_ts + timedelta(minutes=5),
            )
        )
        await db.commit()

    await candidate_outcomes.process_candidate_forward_outcomes(
        now=event_ts + timedelta(minutes=16)
    )

    async with candidate_session() as db:
        outcome = (
            await db.execute(
                select(CandidateForwardOutcome).where(
                    CandidateForwardOutcome.horizon_minutes == 5
                )
            )
        ).scalar_one()

    assert outcome.outcome_kind == "SPOT_ONLY"
    assert outcome.status == "matured"
    assert outcome.spot_return_pct == pytest.approx(0.2)
    assert outcome.execution_aware_return_pct is None
    assert outcome.premium_action_adjusted_return_pct is None


@pytest.mark.asyncio
async def test_different_quote_source_is_not_used(candidate_session):
    event_ts = _event_time()
    async with candidate_session() as db:
        await _add_candidate(
            db,
            action="BUY CE",
            evidence={
                "candidate_contract": _contract(
                    "BUY CE", source="angel_one_websocket"
                )
            },
        )
        await _add_quote(
            db,
            stamp=event_ts + timedelta(minutes=5),
            source="angel_one_rest",
        )
        await db.commit()

    await candidate_outcomes.process_candidate_forward_outcomes(
        now=event_ts + timedelta(minutes=16)
    )

    async with candidate_session() as db:
        outcome = (
            await db.execute(
                select(CandidateForwardOutcome).where(
                    CandidateForwardOutcome.horizon_minutes == 5
                )
            )
        ).scalar_one()

    assert outcome.status == "matured_no_data"
    assert outcome.execution_aware_return_pct is None
    assert outcome.option_target_bid is None


@pytest.mark.asyncio
async def test_processing_is_idempotent(candidate_session):
    event_ts = _event_time()
    async with candidate_session() as db:
        await _add_candidate(
            db,
            action="WAIT",
            reference_price=25000.0,
        )
        await db.commit()

    first = await candidate_outcomes.process_candidate_forward_outcomes(
        now=event_ts + timedelta(minutes=16)
    )
    second = await candidate_outcomes.process_candidate_forward_outcomes(
        now=event_ts + timedelta(minutes=16)
    )

    assert first["outcomes_created"] == 5
    assert second["outcomes_created"] == 0

    async with candidate_session() as db:
        count = (
            await db.execute(
                select(func.count()).select_from(CandidateForwardOutcome)
            )
        ).scalar_one()
    assert count == 5


@pytest.mark.asyncio
async def test_nearest_invalid_quote_is_skipped_for_valid_nearby_quote(
    candidate_session,
):
    event_ts = _event_time()
    async with candidate_session() as db:
        await _add_candidate(
            db,
            action="BUY CE",
            evidence={"candidate_contract": _contract("BUY CE")},
        )
        # Exact target-time quote is crossed and must not be selected.
        await _add_quote(
            db,
            stamp=event_ts + timedelta(minutes=5),
            bid=112.0,
            ask=111.0,
        )
        # A nearby valid quote should be selected instead.
        await _add_quote(
            db,
            stamp=event_ts + timedelta(minutes=6),
            bid=108.0,
            ask=110.0,
        )
        await db.commit()

    await candidate_outcomes.process_candidate_forward_outcomes(
        now=event_ts + timedelta(minutes=16)
    )

    async with candidate_session() as db:
        outcome = (
            await db.execute(
                select(CandidateForwardOutcome).where(
                    CandidateForwardOutcome.horizon_minutes == 5
                )
            )
        ).scalar_one()

    assert outcome.status == "matured"
    assert outcome.option_target_bid == 108.0
    assert outcome.option_target_ask == 110.0
    assert outcome.option_quote_count == 1


@pytest.mark.asyncio
async def test_option_quote_after_derivatives_close_is_excluded(
    candidate_session, monkeypatch
):
    event_ts = _event_time()
    target_ts = event_ts + timedelta(minutes=5)
    close_ts = target_ts

    async with candidate_session() as db:
        opportunity = await _add_candidate(
            db,
            action="BUY CE",
            evidence={"candidate_contract": _contract("BUY CE")},
        )
        await db.commit()

        outcome = await candidate_outcomes._create_outcome(
            db, opportunity, 5
        )
        await db.commit()

        # The session closes exactly at the target timestamp.
        monkeypatch.setattr(
            candidate_outcomes,
            "_session_valid",
            lambda *_args, **_kwargs: (
                True, target_ts, close_ts, None
            ),
        )

        # This quote is within the normal tolerance but after market close.
        await _add_quote(
            db,
            stamp=target_ts + timedelta(minutes=1),
            bid=120.0,
            ask=121.0,
        )
        # This quote is before close and must be the only eligible quote.
        await _add_quote(
            db,
            stamp=target_ts - timedelta(minutes=1),
            bid=108.0,
            ask=110.0,
        )
        await db.commit()

        await candidate_outcomes._load_target_option(db, outcome)
        await db.commit()

        assert outcome.option_target_recorded_at == target_ts - timedelta(
            minutes=1
        )
        assert outcome.option_target_bid == 108.0
        assert outcome.option_target_ask == 110.0
        assert outcome.option_quote_count == 1


@pytest.mark.asyncio
async def test_wait_spot_quote_after_cash_close_is_excluded(
    candidate_session, monkeypatch
):
    event_ts = _event_time()
    target_ts = event_ts + timedelta(minutes=5)
    close_ts = target_ts

    async with candidate_session() as db:
        opportunity = await _add_candidate(
            db,
            action="WAIT",
            reference_price=25000.0,
        )
        await db.commit()

        outcome = await candidate_outcomes._create_outcome(
            db, opportunity, 5
        )
        await db.commit()

        monkeypatch.setattr(
            candidate_outcomes,
            "_session_valid",
            lambda *_args, **_kwargs: (
                True, target_ts, close_ts, None
            ),
        )
        monkeypatch.setattr(
            candidate_outcomes,
            "_cash_close_utc",
            lambda *_args, **_kwargs: close_ts,
        )

        # Post-close observation is closer to target but must be excluded.
        db.add(
            MarketData(
                symbol="NIFTY",
                price=25100.0,
                timestamp=target_ts + timedelta(minutes=1),
            )
        )
        # Pre-close observation is eligible.
        db.add(
            MarketData(
                symbol="NIFTY",
                price=25050.0,
                timestamp=target_ts - timedelta(minutes=1),
            )
        )
        await db.commit()

        await candidate_outcomes._load_target_spot(db, outcome)
        await db.commit()

        assert outcome.spot_target_observed_at == (
            target_ts - timedelta(minutes=1)
        )
        assert outcome.spot_target_price == 25050.0
        assert outcome.spot_return_pct == pytest.approx(0.2)


@pytest.mark.asyncio
async def test_candidate_outcomes_commit_in_bounded_candidate_chunks(candidate_session):
    async with candidate_session() as db:
        for index in range(11):
            event_ts = _event_time() + timedelta(minutes=index)
            await _add_candidate(
                db, action="WAIT", timestamp=event_ts
            )
        await db.commit()

    stats = await candidate_outcomes.process_candidate_forward_outcomes(
        now=_event_time() + timedelta(hours=2)
    )

    assert stats["opportunities_seen"] == 11
    assert stats["outcomes_created"] == 55
    # Two creation commits plus six grading commits for 55 outcomes.
    assert stats["transactions_committed"] == 8

    async with candidate_session() as db:
        count = await db.scalar(
            select(func.count()).select_from(CandidateForwardOutcome)
        )

    assert count == 55



def test_candidate_pending_batch_uses_skip_locked_and_transaction_limit():
    statement = candidate_outcomes._locked_pending_outcomes_stmt()
    compiled = str(
        statement.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

    assert "FOR UPDATE SKIP LOCKED" in compiled
    assert "LIMIT 10" in compiled
    assert "candidate_forward_outcomes.status = 'pending'" in compiled
    assert "candidate_forward_outcomes.target_timestamp ASC" in compiled
