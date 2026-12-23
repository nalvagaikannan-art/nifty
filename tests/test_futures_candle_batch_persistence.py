import pytest
from datetime import datetime, timezone

from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.services.futures_candle_store as candle_store
from app.database import Base
from app.models import FuturesCandle


@pytest.fixture
async def candle_db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    Session = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(candle_store, "AsyncSessionLocal", Session)

    counts = {"candle_selects": 0}

    def count_selects(conn, cursor, statement, parameters, context, executemany):
        normalized = statement.lstrip().upper()
        if normalized.startswith("SELECT") and "FUTURES_CANDLES" in normalized:
            counts["candle_selects"] += 1

    event.listen(engine.sync_engine, "before_cursor_execute", count_selects)
    yield Session, counts
    event.remove(engine.sync_engine, "before_cursor_execute", count_selects)
    await engine.dispose()


def contract(token="NIFTY-TOKEN"):
    return {
        "token": token,
        "exchange": "NFO",
        "expiry": "2026-12-31",
        "tradingsymbol": f"NIFTY26DEC{token[-5:]}FUT",
    }


def bars(close=25000.0):
    return [
        {
            "timestamp": "2026-12-22T10:00:00+05:30",
            "open": close - 2,
            "high": close + 3,
            "low": close - 4,
            "close": close,
            "volume": 120,
        },
        {
            "timestamp": "2026-12-22T10:01:00+05:30",
            "open": close - 1,
            "high": close + 4,
            "low": close - 3,
            "close": close + 1,
            "volume": 140,
        },
    ]


@pytest.mark.asyncio
async def test_batch_writer_inserts_then_updates_with_one_select(candle_db):
    Session, counts = candle_db
    fetched_at = datetime(2026, 12, 22, 5, 0, tzinfo=timezone.utc).replace(tzinfo=None)

    inserted, updated = await candle_store._persist_futures_candles(
        "NIFTY", contract(), bars(), fetched_at
    )
    assert (inserted, updated) == (2, 0)
    assert counts["candle_selects"] == 1

    counts["candle_selects"] = 0
    later_fetch = fetched_at.replace(minute=1)
    inserted, updated = await candle_store._persist_futures_candles(
        "NIFTY", contract(), bars(close=25100.0), later_fetch
    )
    assert (inserted, updated) == (0, 2)
    assert counts["candle_selects"] == 1

    async with Session() as session:
        rows = (
            await session.scalars(
                select(FuturesCandle).order_by(FuturesCandle.timestamp)
            )
        ).all()

    assert len(rows) == 2
    assert rows[0].close == 25100.0
    assert rows[0].volume == 120
    assert rows[0].fetched_at == later_fetch


@pytest.mark.asyncio
async def test_batch_writer_deduplicates_repeated_minute_and_keeps_contract_scope(candle_db):
    Session, counts = candle_db
    fetched_at = datetime(2026, 12, 22, 5, 0)

    repeated = bars()[:1] + [
        {
            **bars(close=25200.0)[0],
            "timestamp": "2026-12-22T10:00:00+05:30",
        }
    ]

    inserted, updated = await candle_store._persist_futures_candles(
        "NIFTY", contract(), repeated, fetched_at
    )
    assert (inserted, updated) == (1, 0)
    assert counts["candle_selects"] == 1

    counts["candle_selects"] = 0
    inserted, updated = await candle_store._persist_futures_candles(
        "NIFTY", contract(token="OTHER-TOKEN"), bars()[:1], fetched_at
    )
    assert (inserted, updated) == (1, 0)
    assert counts["candle_selects"] == 1

    async with Session() as session:
        rows = (await session.scalars(select(FuturesCandle))).all()

    assert len(rows) == 2
    assert {row.instrument_token for row in rows} == {
        "NIFTY-TOKEN",
        "OTHER-TOKEN",
    }
    original = next(row for row in rows if row.instrument_token == "NIFTY-TOKEN")
    assert original.close == 25200.0


@pytest.mark.asyncio
async def test_batch_writer_rejects_non_finite_and_invalid_prices(candle_db):
    Session, counts = candle_db
    fetched_at = datetime(2026, 12, 22, 5, 0)

    invalid_bars = [
        {**bars()[0], "open": float("nan")},
        {**bars()[0], "high": float("inf")},
        {**bars()[0], "low": float("-inf")},
        {**bars()[0], "high": 10.0},
    ]

    inserted, updated = await candle_store._persist_futures_candles(
        "NIFTY", contract(), invalid_bars, fetched_at
    )

    assert (inserted, updated) == (0, 0)
    assert counts["candle_selects"] == 0

    async with Session() as session:
        rows = (await session.scalars(select(FuturesCandle))).all()

    assert rows == []
