from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models import (
    DailySignalLedger,
    ForwardPaperOutcome,
    ShadowPaperOutcome,
    MarketData,
    OptionQuoteHistory,
)
from app.services import forward_paper_outcomes as outcomes
from sqlalchemy.dialects import postgresql


@pytest.fixture
async def outcome_session(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(outcomes, "AsyncSessionLocal", factory)
    yield factory
    await engine.dispose()


def _entry_row(symbol, action, lifecycle, event_ts, eligible=True):
    from app.services.entry_risk_authority import build_entry_risk_authority

    lot_size = {
        "NIFTY": 65,
        "BANKNIFTY": 30,
        "FINNIFTY": 60,
        "SENSEX": 20,
    }[symbol]
    option_type = "CE" if action.endswith("CE") else "PE"
    decision_action = action if eligible else "WAIT"
    authority = None

    if eligible and action in ("BUY CE", "BUY PE"):
        stop = 80.0
        risk_per_lot = (100.0 - stop) * lot_size
        authority = build_entry_risk_authority(
            action=action,
            risk_assessment={
                "allowed": True,
                "lots": 1,
                "quantity": lot_size,
                "max_loss": risk_per_lot,
                "max_risk_amount": risk_per_lot,
                "risk_per_lot": risk_per_lot,
                "no_trade_reasons": [],
                "reasons": ["Test approval"],
                "warnings": [],
            },
            selected_contract={
                "symbol": symbol,
                "expiry": "29OCT2026",
                "strike": 25000.0,
                "type": option_type,
                "entry_price": 100.0,
                "sl": stop,
            },
            trade_levels={
                "option_entry": 100.0,
                "option_sl": stop,
                "option_rr_ratio": 2.0,
            },
            lot_size=lot_size,
        )

    capture = {
        "schema_version": 2,
        "eligible": eligible,
        "actual_trade": False,
        "entry_risk_authority": authority,
        "contract": {
            "expiry": "29OCT2026",
            "strike": 25000.0,
            "option_type": option_type,
            "lot_size": lot_size,
        },
        "quote": {
            "ltp": 100.0,
            "entry_price": 100.0,
            "bid": 99.0,
            "ask": 101.0,
            "price_source": "angel_one_websocket",
        },
        "spot": {
            "price": 20000.0,
            "data_source": "test_fixture",
        },
    }
    decision = {
        "metadata_version": 2,
        "fresh_entry_allowed": eligible,
        "entry_risk_authority": authority,
        "lifecycle": lifecycle,
        "signal_action": decision_action,
        "entry_gate": {"allowed": eligible},
    }
    snapshot = {
        "entry_price": 100.0,
        "sl": 80.0,
        "ltp": 100.0,
        "bid": 99.0,
        "ask": 101.0,
        "price_source": "angel_one_websocket",
        "lot_size": lot_size,
        "forward_paper_capture": capture,
        "strategy_decision": decision,
    }
    return DailySignalLedger(
        timestamp=event_ts,
        symbol=symbol,
        action=action,
        option_type=option_type,
        strike=25000.0,
        expiry="29OCT2026",
        spot=20000.0,
        option_ltp_snapshot=100.0,
        entry_price=100.0,
        signal_strength=70.0,
        confidence=60.0,
        lifecycle=lifecycle,
        confirmations=3,
        market_snapshot_timestamp=event_ts.isoformat(),
        technical_data_source="test",
        confluence={},
        mtf_freshness={},
        entry_snapshot=snapshot,
        outcome=None,
        ledger_key=f"{symbol}|{action}|{event_ts.isoformat()}",
    )



def _quote(symbol, timestamp, ltp, option_type="CE", source="angel_one_websocket"):
    return OptionQuoteHistory(
        recorded_at=timestamp,
        symbol=symbol,
        expiry="29OCT2026",
        strike=25000.0,
        option_type=option_type,
        last_price=ltp,
        bid=ltp - 1.0,
        ask=ltp + 1.0,
        quote_source=source,
        ws_received_at=timestamp.replace(tzinfo=timezone.utc).timestamp()
        if source == "angel_one_websocket" else None,
        ws_exchange_timestamp=timestamp.replace(tzinfo=timezone.utc).isoformat()
        if source == "angel_one_websocket" else None,
        ws_exchange_timestamp_ms=None,
    )


def test_scheduler_batch_query_locks_ledger_rows_on_postgresql():
    cutoff = datetime(2026, 12, 1, 0, 0)
    now = datetime(2026, 12, 5, 10, 0)

    statement = outcomes._locked_ledger_batch_stmt(cutoff, now, 2500)
    compiled = str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))

    assert "FOR UPDATE" in compiled
    assert "LIMIT 2000" in compiled
    assert "daily_signal_ledger.timestamp DESC" in compiled
    assert "daily_signal_ledger.id DESC" in compiled


def test_existing_outcomes_are_grouped_once_by_ledger_id():
    rows = [
        SimpleNamespace(ledger_id=10, horizon_minutes=5),
        SimpleNamespace(ledger_id=10, horizon_minutes=15),
        SimpleNamespace(ledger_id=20, horizon_minutes=5),
    ]

    grouped = outcomes._group_existing_outcomes(rows)

    assert grouped[10] == rows[:2]
    assert grouped[20] == rows[2:]
    assert grouped.get(30, ()) == ()


@pytest.mark.asyncio
async def test_all_four_symbols_persist_independent_horizons_idempotently(outcome_session):
    event = datetime(2026, 10, 27, 4, 0)  # 09:30 IST, UTC-naive DB timestamp
    symbol_cases = [
        ("NIFTY", "BUY CE", "CONFIRMED_CALL", 1.0, 1.0),
        ("NIFTY", "BUY PE", "CONFIRMED_PUT", -1.0, 1.0),
        ("BANKNIFTY", "BUY CE", "CONFIRMED_CALL", 1.0, 1.0),
        ("BANKNIFTY", "BUY PE", "CONFIRMED_PUT", -1.0, 1.0),
        ("FINNIFTY", "BUY CE", "CONFIRMED_CALL", 1.0, 1.0),
        ("FINNIFTY", "BUY PE", "CONFIRMED_PUT", -1.0, 1.0),
        ("SENSEX", "BUY CE", "CONFIRMED_CALL", 1.0, 1.0),
        ("SENSEX", "BUY PE", "CONFIRMED_PUT", -1.0, 1.0),
    ]

    async with outcome_session() as session:
        for symbol, action, lifecycle, spot_sign, option_sign in symbol_cases:
            session.add(_entry_row(symbol, action, lifecycle, event))
            # Include a slightly adverse observation before the 5-minute target.
            adverse_ltp = 99.5 if action.startswith("BUY") else 100.5
            session.add(_quote(symbol, event + timedelta(minutes=1), adverse_ltp, option_type=("CE" if action.endswith("CE") else "PE")))

            for horizon in outcomes.OUTCOME_HORIZONS_MINUTES:
                target = event + timedelta(minutes=horizon)
                spot_price = 20000.0 + spot_sign * horizon
                option_ltp = 100.0 + option_sign * horizon
                session.add(
                    MarketData(
                        symbol=symbol,
                        price=spot_price,
                        timestamp=target,
                    )
                )
                session.add(_quote(symbol, target, option_ltp, option_type=("CE" if action.endswith("CE") else "PE")))
        await session.commit()

    result = await outcomes.process_forward_paper_outcomes(
        now=event + timedelta(minutes=70)
    )
    assert result["eligible_entries"] == 8
    assert result["outcome_rows_created"] == 40
    assert result["matured_rows"] == 40

    async with outcome_session() as session:
        rows = (
            await session.execute(
                select(ForwardPaperOutcome).order_by(
                    ForwardPaperOutcome.symbol,
                    ForwardPaperOutcome.horizon_minutes,
                )
            )
        ).scalars().all()

    assert len(rows) == 40
    assert {row.symbol for row in rows} == {
        "NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"
    }
    for symbol in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"):
        selected = [row for row in rows if row.symbol == symbol]
        assert [row.horizon_minutes for row in selected] == [5, 5, 10, 10, 15, 15, 30, 30, 60, 60]
        assert all(row.status == "matured" for row in selected)
        # CE and PE entries share the same underlying spot path. Their
        # directional returns must therefore have opposite signs, not both
        # be positive; premium returns are checked independently below.
        for horizon in outcomes.OUTCOME_HORIZONS_MINUTES:
            horizon_rows = [row for row in selected if row.horizon_minutes == horizon]
            assert len(horizon_rows) == 2
            assert all(row.spot_directional_return_pct is not None for row in horizon_rows)
            assert sorted(row.spot_directional_return_pct > 0 for row in horizon_rows) == [False, True]
        assert all(row.premium_action_adjusted_return_pct > 0 for row in selected)
        assert all(row.execution_aware_return_pct is not None for row in selected)
        assert all(row.mfe_pct is not None for row in selected)
        assert all(row.mae_pct is not None for row in selected)
        assert all(row.option_quote_source == "angel_one_websocket" for row in selected)
        assert all(row.details["actual_trade"] is False for row in selected)

    repeated = await outcomes.process_forward_paper_outcomes(
        now=event + timedelta(minutes=70)
    )
    assert repeated["outcome_rows_created"] == 0
    assert repeated["outcome_rows_updated"] == 0
    assert repeated["terminal_rows_skipped"] == 40


@pytest.mark.asyncio
async def test_source_mismatch_is_not_used_for_option_outcome(outcome_session):
    event = datetime(2026, 10, 27, 4, 0)
    async with outcome_session() as session:
        session.add(_entry_row("NIFTY", "BUY CE", "CONFIRMED_CALL", event))
        session.add(
            MarketData(
                symbol="NIFTY",
                price=20005.0,
                timestamp=event + timedelta(minutes=5),
            )
        )
        # Same contract, but not the frozen entry source. Must not be used.
        session.add(
            _quote(
                "NIFTY",
                event + timedelta(minutes=5),
                125.0,
                source="angel_one_rest",
            )
        )
        await session.commit()

    result = await outcomes.process_forward_paper_outcomes(
        now=event + timedelta(minutes=15)
    )
    assert result["eligible_entries"] == 1

    async with outcome_session() as session:
        row = (
            await session.execute(
                select(ForwardPaperOutcome).where(
                    ForwardPaperOutcome.horizon_minutes == 5
                )
            )
        ).scalar_one()

    assert row.status == "matured_partial"
    assert row.spot_return_pct is not None
    assert row.option_target_ltp is None
    assert row.premium_action_adjusted_return_pct is None
    assert row.details["option_status"] == "no_matching_source_quote"


@pytest.mark.asyncio
async def test_out_of_session_horizon_is_not_graded(outcome_session):
    event = datetime(2026, 10, 27, 9, 30)  # 15:00 IST
    async with outcome_session() as session:
        session.add(_entry_row("SENSEX", "BUY PE", "CONFIRMED_PUT", event))
        await session.commit()

    result = await outcomes.process_forward_paper_outcomes(
        now=event + timedelta(minutes=40)
    )
    assert result["eligible_entries"] == 1

    async with outcome_session() as session:
        row = (
            await session.execute(
                select(ForwardPaperOutcome).where(
                    ForwardPaperOutcome.symbol == "SENSEX",
                    ForwardPaperOutcome.horizon_minutes == 60,
                )
            )
        ).scalar_one()

    assert row.status == "session_unavailable"
    assert row.details["reason"] == "target_outside_same_nse_session"


@pytest.mark.asyncio
async def test_ineligible_row_does_not_create_outcome_records(outcome_session):
    event = datetime(2026, 10, 27, 4, 0)
    async with outcome_session() as session:
        session.add(
            _entry_row(
                "NIFTY", "BUY CE", "CONFIRMED_CALL", event, eligible=False
            )
        )
        await session.commit()

    result = await outcomes.process_forward_paper_outcomes(
        now=event + timedelta(minutes=70)
    )
    assert result["eligible_entries"] == 0
    assert result["outcome_rows_created"] == 0

    async with outcome_session() as session:
        count = await session.scalar(
            select(__import__("sqlalchemy").func.count())
            .select_from(ForwardPaperOutcome)
        )
    assert count == 0


@pytest.mark.asyncio
async def test_blank_ledger_expiry_does_not_create_forward_outcomes(outcome_session):
    event = datetime(2026, 10, 27, 4, 0)
    entry = _entry_row("NIFTY", "BUY CE", "CONFIRMED_CALL", event)
    entry.expiry = ""

    # Keep the frozen V2 capture and risk approvals valid.
    assert entry.entry_snapshot["forward_paper_capture"]["contract"]["expiry"]
    assert entry.entry_snapshot["strategy_decision"]["metadata_version"] == 2

    async with outcome_session() as session:
        session.add(entry)
        await session.commit()

    result = await outcomes.process_forward_paper_outcomes(
        now=event + timedelta(minutes=70)
    )

    assert result["eligible_entries"] == 0
    assert result["outcome_rows_created"] == 0

    async with outcome_session() as session:
        count = await session.scalar(
            select(__import__("sqlalchemy").func.count())
            .select_from(ForwardPaperOutcome)
        )
    assert count == 0


@pytest.mark.asyncio
async def test_legacy_v1_entry_does_not_create_new_outcome_rows(outcome_session):
    event = datetime(2026, 10, 27, 4, 0)
    entry = _entry_row("NIFTY", "BUY CE", "CONFIRMED_CALL", event)
    capture = entry.entry_snapshot["forward_paper_capture"]
    decision = entry.entry_snapshot["strategy_decision"]
    capture["schema_version"] = 1
    capture.pop("entry_risk_authority", None)
    decision["metadata_version"] = 1
    decision.pop("entry_risk_authority", None)

    async with outcome_session() as session:
        session.add(entry)
        await session.commit()

    result = await outcomes.process_forward_paper_outcomes(
        now=event + timedelta(minutes=70)
    )
    assert result["eligible_entries"] == 0
    assert result["legacy_pending_entries"] == 0
    assert result["outcome_rows_created"] == 0

    async with outcome_session() as session:
        count = await session.scalar(
            select(__import__("sqlalchemy").func.count())
            .select_from(ForwardPaperOutcome)
        )
    assert count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "lifecycle"),
    [("BUY CE", "CONFIRMED_CALL"), ("SELL CE", "CONFIRMED_PUT")],
)
async def test_existing_legacy_v1_pending_outcome_continues_grading(
    outcome_session, action, lifecycle
):
    event = datetime(2026, 10, 27, 4, 0)
    entry = _entry_row("NIFTY", action, lifecycle, event)
    capture = entry.entry_snapshot["forward_paper_capture"]
    decision = entry.entry_snapshot["strategy_decision"]
    capture["schema_version"] = 1
    capture.pop("entry_risk_authority", None)
    decision["metadata_version"] = 1
    decision.pop("entry_risk_authority", None)

    async with outcome_session() as session:
        session.add(entry)
        await session.flush()
        session.add(
            ForwardPaperOutcome(
                ledger_id=entry.id,
                symbol="NIFTY",
                horizon_minutes=5,
                event_timestamp=event,
                target_timestamp=event + timedelta(minutes=5),
                status="pending",
                status_reason="Legacy pending row",
                details={
                    "schema_version": 1,
                    "actual_trade": False,
                    "state": "pending",
                },
            )
        )
        session.add(
            MarketData(
                symbol="NIFTY",
                price=20005.0,
                timestamp=event + timedelta(minutes=5),
            )
        )
        session.add(
            _quote(
                "NIFTY",
                event + timedelta(minutes=5),
                125.0,
                source="angel_one_rest",
            )
        )
        await session.commit()

    result = await outcomes.process_forward_paper_outcomes(
        now=event + timedelta(minutes=20)
    )
    assert result["eligible_entries"] == 0
    assert result["legacy_pending_entries"] == 1
    assert result["outcome_rows_created"] == 0
    assert result["outcome_rows_updated"] == 1

    async with outcome_session() as session:
        row = (
            await session.execute(
                select(ForwardPaperOutcome).where(
                    ForwardPaperOutcome.horizon_minutes == 5
                )
            )
        ).scalar_one()
    assert row.status == "matured_partial"

@pytest.mark.asyncio
async def test_outcome_scheduler_runs_even_if_market_closed(monkeypatch):
    import asyncio
    from app.services import forward_paper_outcomes as outcome_service
    from app.services import history_collector

    processor_calls = []
    sleep_calls = []

    async def fake_process_forward_paper_outcomes():
        processor_calls.append(True)
        return {
            "ledger_rows_seen": 0,
            "eligible_entries": 0,
            "outcome_rows_created": 0,
            "outcome_rows_updated": 0,
            "pending_rows": 0,
            "matured_rows": 0,
            "session_unavailable_rows": 0,
        }

    async def fake_process_shadow_paper_outcomes():
        processor_calls.append("shadow")
        return {
            "ledger_rows_seen": 0,
            "eligible_entries": 0,
            "outcome_rows_created": 0,
            "outcome_rows_updated": 0,
            "pending_rows": 0,
            "matured_rows": 0,
            "session_unavailable_rows": 0,
        }

    async def controlled_sleep(seconds):
        sleep_calls.append(seconds)
        # Allow startup delay and one complete grading iteration, then stop.
        if len(sleep_calls) == 2:
            raise asyncio.CancelledError()

    monkeypatch.setattr(
        outcome_service,
        "process_forward_paper_outcomes",
        fake_process_forward_paper_outcomes,
    )
    monkeypatch.setattr(
        outcome_service,
        "process_shadow_paper_outcomes",
        fake_process_shadow_paper_outcomes,
    )
    monkeypatch.setattr(history_collector.asyncio, "sleep", controlled_sleep)

    with pytest.raises(asyncio.CancelledError):
        await history_collector.run_periodic_forward_paper_outcomes()

    assert processor_calls == [True, "shadow"]
    assert sleep_calls[0] == history_collector.PAPER_OUTCOME_GRADING_START_DELAY_SEC
    assert sleep_calls[1] == pytest.approx(
        history_collector.PAPER_OUTCOME_GRADING_INTERVAL_SEC,
        abs=0.01,
    )



@pytest.mark.asyncio


@pytest.mark.asyncio
async def test_sell_actions_never_create_new_shadow_outcomes(outcome_session):
    event = datetime(2026, 10, 27, 4, 0)
    sell_cases = [
        (symbol, action, lifecycle)
        for symbol in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX")
        for action, lifecycle in (("SELL CE", "CONFIRMED_PUT"), ("SELL PE", "CONFIRMED_CALL"))
    ]
    async with outcome_session() as session:
        for symbol, action, lifecycle in sell_cases:
            session.add(_entry_row(symbol, action, lifecycle, event))
        await session.commit()

    result = await outcomes.process_forward_paper_outcomes(
        now=event + timedelta(minutes=70)
    )
    assert result["eligible_entries"] == 0
    assert result["outcome_rows_created"] == 0

    async with outcome_session() as session:
        count = await session.scalar(
            select(__import__("sqlalchemy").func.count()).select_from(ForwardPaperOutcome)
        )
    assert count == 0



@pytest.mark.asyncio
async def test_shadow_processor_captures_confirmed_buy_only_for_all_symbols(
    outcome_session,
):
    event = datetime(2026, 10, 27, 4, 0)
    cases = [
        (symbol, action, "CONFIRMED_CALL" if action.endswith("CE") else "CONFIRMED_PUT")
        for symbol in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX")
        for action in ("BUY CE", "SELL CE", "BUY PE", "SELL PE")
    ]

    async with outcome_session() as session:
        for symbol, action, lifecycle in cases:
            session.add(_entry_row(symbol, action, lifecycle, event, eligible=True))
        await session.commit()

    result = await outcomes.process_shadow_paper_outcomes(
        now=event + timedelta(minutes=70)
    )
    assert result["eligible_entries"] == 8
    assert result["outcome_rows_created"] == 40
    assert result["matured_rows"] == 40

    async with outcome_session() as session:
        rows = (
            await session.execute(select(ShadowPaperOutcome))
        ).scalars().all()
        approved_rows = (
            await session.execute(select(ForwardPaperOutcome))
        ).scalars().all()

    assert len(rows) == 40
    assert len(approved_rows) == 0
    assert {row.details["entry_classification"] for row in rows} == {
        "CONFIRMED_SHADOW"
    }
    assert all(row.details["actual_trade"] is False for row in rows)

    repeated = await outcomes.process_shadow_paper_outcomes(
        now=event + timedelta(minutes=70)
    )
    assert repeated["outcome_rows_created"] == 0
    assert repeated["outcome_rows_updated"] == 0
    assert repeated["terminal_rows_skipped"] == 40



@pytest.mark.asyncio
async def test_shadow_processor_rejects_lifecycle_action_mismatch(outcome_session):
    event = datetime(2026, 10, 27, 4, 0)
    entry = _entry_row("NIFTY", "BUY CE", "CONFIRMED_CALL", event)
    entry.entry_snapshot["strategy_decision"]["lifecycle"] = "CONFIRMED_PUT"

    async with outcome_session() as session:
        session.add(entry)
        await session.commit()

    result = await outcomes.process_shadow_paper_outcomes(
        now=event + timedelta(minutes=70)
    )
    assert result["eligible_entries"] == 0
    assert result["outcome_rows_created"] == 0

    async with outcome_session() as session:
        count = await session.scalar(
            select(__import__("sqlalchemy").func.count())
            .select_from(ShadowPaperOutcome)
        )
    assert count == 0

async def _grade_sampled_sl_fixture(
    session, event, target, sample_end, quotes
):
    entry = _entry_row(
        "NIFTY", "BUY CE", "CONFIRMED_CALL", event
    )
    session.add(entry)
    await session.flush()

    outcome = ForwardPaperOutcome(
        ledger_id=entry.id,
        symbol="NIFTY",
        horizon_minutes=30,
        event_timestamp=event,
        target_timestamp=target,
        status="pending",
        status_reason="QA pending",
    )
    session.add(outcome)
    for quote in quotes:
        session.add(quote)
    await session.flush()

    await outcomes._grade_matured_horizon(
        session,
        entry,
        outcome,
        event,
        target,
        event + timedelta(hours=6),
        sample_end,
        sample_end=sample_end,
    )
    return outcome


@pytest.mark.asyncio
async def test_sampled_sl_uses_full_window_after_target_quote(outcome_session):
    event = datetime(2026, 10, 27, 4, 0)
    target = event + timedelta(minutes=30)
    sample_end = target + timedelta(minutes=10)

    async with outcome_session() as session:
        outcome = await _grade_sampled_sl_fixture(
            session,
            event,
            target,
            sample_end,
            [
                _quote("NIFTY", event + timedelta(minutes=25), 105),
                _quote("NIFTY", target, 106),
                _quote("NIFTY", target + timedelta(minutes=5), 70),
            ],
        )

        barrier = outcome.details["sampled_barrier_outcome"]
        assert outcome.option_target_ltp == 106
        assert barrier["status"] == "STOP_LOSS_CROSSED_IN_SAMPLED_QUOTES"
        assert barrier["stop_loss_sampled_price"] == 70
        assert barrier["stop_loss_at"] == (
            target + timedelta(minutes=5)
        ).isoformat() + "Z"

        # MFE/MAE remain bounded by the selected target quote.
        assert outcome.mfe_pct == pytest.approx(6.0)
        assert outcome.mae_pct == pytest.approx(5.0)
        assert outcome.details["sampled_sl_window_complete"] is True


@pytest.mark.asyncio
async def test_sampled_sl_runs_when_target_window_has_no_quote(outcome_session):
    event = datetime(2026, 10, 27, 4, 0)
    target = event + timedelta(minutes=30)
    sample_end = target + timedelta(minutes=10)

    async with outcome_session() as session:
        outcome = await _grade_sampled_sl_fixture(
            session,
            event,
            target,
            sample_end,
            [
                # This quote is before the target quote search window (+20m),
                # but inside the full sampled SL window.
                _quote("NIFTY", event + timedelta(minutes=5), 70),
            ],
        )

        barrier = outcome.details["sampled_barrier_outcome"]
        assert outcome.option_target_ltp is None
        assert barrier["status"] == "STOP_LOSS_CROSSED_IN_SAMPLED_QUOTES"
        assert barrier["stop_loss_sampled_price"] == 70
        assert outcome.details["sampled_sl_window_complete"] is True


@pytest.mark.asyncio
async def test_sampled_sl_truncation_does_not_claim_stop_not_touched(
    outcome_session, monkeypatch
):
    event = datetime(2026, 10, 27, 4, 0)
    target = event + timedelta(minutes=30)
    sample_end = target + timedelta(minutes=10)
    monkeypatch.setattr(outcomes, "MAX_QUOTES_PER_CONTRACT", 2)

    async with outcome_session() as session:
        outcome = await _grade_sampled_sl_fixture(
            session,
            event,
            target,
            sample_end,
            [
                _quote("NIFTY", event + timedelta(minutes=1), 99),
                _quote("NIFTY", event + timedelta(minutes=2), 98),
                _quote("NIFTY", event + timedelta(minutes=3), 97),
            ],
        )

        barrier = outcome.details["sampled_barrier_outcome"]
        assert barrier["status"] == "SAMPLE_WINDOW_TRUNCATED"
        assert barrier["reason"] == (
            "QUOTE_LIMIT_REACHED_NO_COMPLETE_NEGATIVE_RESULT"
        )
        assert outcome.details["sampled_sl_window_complete"] is False

def test_sampled_barriers_fall_back_to_nested_risk_when_top_level_is_none():
    event = datetime(2026, 10, 27, 4, 0)
    result = outcomes._sampled_stop_loss_outcome(
        "BUY CE", 100.0,
        {"sl": None, "t1": None, "t2": None, "t3": None,
         "risk": {"sl": 80.0, "t1": 110.0, "t2": 120.0, "t3": 130.0}},
        [(event + timedelta(minutes=1), 111.0),
         (event + timedelta(minutes=2), 79.0)],
    )

    assert result["target_levels"] == {"T1": 110.0, "T2": 120.0, "T3": 130.0}
    assert result["first_barrier"] == "T1"
    assert result["stop_loss_status"] == "STOP_LOSS_CROSSED_IN_SAMPLED_QUOTES"


def test_sampled_barriers_prefer_valid_top_level_values_over_nested_risk():
    event = datetime(2026, 10, 27, 4, 0)
    result = outcomes._sampled_stop_loss_outcome(
        "BUY CE", 100.0,
        {"sl": 80.0, "t1": 110.0, "t2": 120.0, "t3": 130.0,
         "risk": {"sl": 90.0, "t1": 105.0, "t2": 115.0, "t3": 125.0}},
        [(event + timedelta(minutes=1), 106.0)],
    )

    assert result["target_levels"] == {"T1": 110.0, "T2": 120.0, "T3": 130.0}
    assert result["stop_loss_status"] == "STOP_NOT_TOUCHED_IN_SAMPLED_QUOTES"

def test_sampled_target_first_is_recorded_before_later_stop():
    event = datetime(2026, 10, 27, 4, 0)
    result = outcomes._sampled_stop_loss_outcome(
        "BUY CE",
        100.0,
        {"sl": 80.0, "t1": 110.0, "t2": 120.0, "t3": 130.0},
        [
            (event + timedelta(minutes=1), 111.0),
            (event + timedelta(minutes=2), 121.0),
            (event + timedelta(minutes=3), 79.0),
        ],
    )

    assert result["first_barrier"] == "T1"
    assert result["status"] == "TARGET_T1_CROSSED_IN_SAMPLED_QUOTES"
    assert result["target_status"] == "TARGET_CROSSED_IN_SAMPLED_QUOTES"
    assert result["targets_before_stop"] == ["T1", "T2"]
    assert result["targets_after_stop"] == []
    assert result["stop_loss_status"] == "STOP_LOSS_CROSSED_IN_SAMPLED_QUOTES"


def test_sampled_stop_first_keeps_later_target_separate():
    event = datetime(2026, 10, 27, 4, 0)
    result = outcomes._sampled_stop_loss_outcome(
        "BUY PE",
        100.0,
        {"sl": 80.0, "t1": 110.0, "t2": 120.0, "t3": 130.0},
        [
            (event + timedelta(minutes=1), 79.0),
            (event + timedelta(minutes=2), 111.0),
        ],
    )

    assert result["first_barrier"] == "STOP_LOSS"
    assert result["targets_before_stop"] == []
    assert result["targets_after_stop"] == ["T1"]
    assert result["target_status"] == "TARGET_CROSSED_IN_SAMPLED_QUOTES"


def test_sampled_same_timestamp_target_and_stop_is_ambiguous():
    event = datetime(2026, 10, 27, 4, 0)
    result = outcomes._sampled_stop_loss_outcome(
        "BUY CE",
        100.0,
        {"sl": 80.0, "t1": 110.0, "t2": 120.0, "t3": 130.0},
        [(event + timedelta(minutes=1), 111.0), (event + timedelta(minutes=1), 79.0)],
    )

    assert result["first_barrier"] == "AMBIGUOUS_SAME_TIMESTAMP"
    assert result["status"] == "AMBIGUOUS_STOP_TARGET_SAME_TIMESTAMP"


def test_sampled_target_levels_must_be_valid_for_sell_action():
    event = datetime(2026, 10, 27, 4, 0)
    result = outcomes._sampled_stop_loss_outcome(
        "SELL CE",
        100.0,
        {"sl": 120.0, "t1": 90.0, "t2": 80.0, "t3": 70.0},
        [(event + timedelta(minutes=1), 89.0)],
    )

    assert result["first_barrier"] == "T1"
    assert result["targets_before_stop"] == ["T1"]
    assert result["target_levels"] == {"T1": 90.0, "T2": 80.0, "T3": 70.0}

async def test_sampled_sl_window_is_capped_at_derivatives_close(outcome_session):
    event = datetime(2026, 10, 27, 4, 0)
    target = event + timedelta(minutes=30)
    close = event + timedelta(hours=6)
    sample_end = event + timedelta(hours=7)

    async with outcome_session() as session:
        outcome = await _grade_sampled_sl_fixture(
            session,
            event,
            target,
            sample_end,
            [
                _quote("NIFTY", close + timedelta(minutes=5), 70),
            ],
        )

        barrier = outcome.details["sampled_barrier_outcome"]
        assert barrier["sampled_quote_count"] == 0
        assert barrier["status"] == "UNAVAILABLE"
        assert barrier["reason"] == "NO_HORIZON_BOUNDED_SAMPLED_QUOTES"
        assert outcome.details["sampled_sl_window_end"] == close.isoformat()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("processor_name", "outcome_model"),
    [
        ("process_forward_paper_outcomes", ForwardPaperOutcome),
        ("process_shadow_paper_outcomes", ShadowPaperOutcome),
    ],
)
async def test_paper_outcome_processors_commit_in_bounded_ledger_chunks(
    outcome_session, processor_name, outcome_model
):
    event = datetime(2026, 10, 27, 4, 0)
    async with outcome_session() as session:
        for index in range(11):
            session.add(
                _entry_row(
                    "NIFTY",
                    "BUY CE",
                    "CONFIRMED_CALL",
                    event + timedelta(minutes=index),
                )
            )
        await session.commit()

    processor = getattr(outcomes, processor_name)
    result = await processor(now=event + timedelta(hours=3))

    assert result["ledger_rows_seen"] == 11
    assert result["outcome_rows_created"] == 55
    assert result["transactions_committed"] == 2

    async with outcome_session() as session:
        count = await session.scalar(
            select(__import__("sqlalchemy").func.count())
            .select_from(outcome_model)
        )
    assert count == 55

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("processor_name", "outcome_table"),
    [
        ("process_forward_paper_outcomes", "forward_paper_outcomes"),
        ("process_shadow_paper_outcomes", "shadow_paper_outcomes"),
    ],
)
async def test_quote_reads_do_not_autoflush_new_outcomes(
    outcome_session, monkeypatch, processor_name, outcome_table
):
    from sqlalchemy import event

    event_ts = datetime(2026, 10, 27, 4, 0)
    async with outcome_session() as session:
        session.add(
            _entry_row(
                "NIFTY",
                "BUY CE",
                "CONFIRMED_CALL",
                event_ts,
            )
        )
        await session.commit()

    engine = outcome_session.kw["bind"]
    statements = []

    def record_statement(
        connection, cursor, statement, parameters, context, executemany
    ):
        normalized = statement.strip().upper()
        if normalized.startswith("SELECT") and "OPTION_QUOTE_HISTORY" in normalized:
            statements.append("quote_select")
        elif normalized.startswith(("INSERT", "UPDATE")) and outcome_table.upper() in normalized:
            statements.append("outcome_write")

    async def fake_grade(
        session, ledger_row, outcome, event_ts, target_ts, close_utc,
        now_utc, sample_end, entry_classification="FRESH_ENTRY_ALLOWED",
    ):
        outcome.status = "matured"
        await session.execute(select(OptionQuoteHistory).limit(1))
        return "matured"

    event.listen(engine.sync_engine, "before_cursor_execute", record_statement)
    monkeypatch.setattr(outcomes, "_grade_matured_horizon", fake_grade)
    try:
        processor = getattr(outcomes, processor_name)
        await processor(now=event_ts + timedelta(hours=3))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record_statement)

    assert "quote_select" in statements
    assert "outcome_write" in statements
    assert statements.index("quote_select") < statements.index("outcome_write")
