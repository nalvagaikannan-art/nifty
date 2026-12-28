import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

import app.services.opportunity_ledger as opportunity_ledger
from app.database import Base
from app.models import OpportunityLedger


@pytest.fixture
async def opportunity_session(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    monkeypatch.setattr(opportunity_ledger, "AsyncSessionLocal", session_factory)
    yield session_factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_opportunity_persists_even_when_entry_risk_is_denied(opportunity_session):
    result = await opportunity_ledger.record_opportunity(
        event_key="nse-stock:RELIANCE:2026-12-05T09:30:00Z:LONG",
        timestamp="2026-12-05T09:30:10+05:30",
        exchange="NSE",
        segment="FNO",
        symbol="RELIANCE",
        instrument_type="FUTSTK",
        instrument_token="12345",
        tradingsymbol="RELIANCE26DEC FUT",
        direction="LONG",
        opportunity_action="BUY FUTURES",
        quality_score=82,
        confidence=74,
        reference_price=1520.5,
        lifecycle="WATCH",
        risk_status="DENIED",
        risk_reason="Fresh entry not permitted",
        data_source="angel_one",
        data_quality={"fresh": True},
        evidence={"volume_ratio": 2.1, "oi_change_pct": 8.0},
        invalidation={"below": 1498},
    )

    assert result["duplicate"] is False
    async with opportunity_session() as db:
        row = (await db.execute(
            select(OpportunityLedger).where(OpportunityLedger.id == result["id"])
        )).scalar_one()
    assert row.symbol == "RELIANCE"
    assert row.exchange == "NSE"
    assert row.segment == "FNO"
    assert row.risk_status == "DENIED"
    assert row.evidence["volume_ratio"] == 2.1
    assert row.invalidation["below"] == 1498


@pytest.mark.asyncio
async def test_same_opportunity_episode_is_idempotent(opportunity_session):
    payload = dict(
        event_key="mcx:CRUDEOIL:LONG:episode-1",
        timestamp="2026-12-05T10:00:00Z",
        exchange="MCX",
        segment="COMMODITY_FUTURES",
        symbol="CRUDEOIL",
        instrument_type="FUTCOM",
        direction="LONG",
        opportunity_action="BUY FUTURES",
        quality_score=65,
        risk_status="UNASSESSED",
    )
    first = await opportunity_ledger.record_opportunity(**payload)
    second = await opportunity_ledger.record_opportunity(**payload)
    assert first["duplicate"] is False
    assert second["duplicate"] is True
    assert second["id"] == first["id"]

    async with opportunity_session() as db:
        count = (await db.execute(
            select(func.count()).select_from(OpportunityLedger)
        )).scalar_one()
    assert count == 1


@pytest.mark.asyncio
async def test_invalid_required_identity_is_not_persisted(opportunity_session):
    result = await opportunity_ledger.record_opportunity(
        exchange="NSE", segment="FNO", symbol="NIFTY",
        direction="LONG", opportunity_action="BUY CE",
    )
    assert result is None


@pytest.mark.asyncio
async def test_opportunity_history_includes_denied_and_filters_exchange(opportunity_session):
    await opportunity_ledger.record_opportunity(
        event_key="nse:denied:history-test",
        exchange="NSE", segment="FNO", symbol="RELIANCE",
        instrument_type="FUTSTK", direction="LONG",
        opportunity_action="BUY FUTURES", risk_status="DENIED",
        quality_score=82, confidence=74,
    )
    await opportunity_ledger.record_opportunity(
        event_key="mcx:approved:history-test",
        exchange="MCX", segment="COMMODITY_FUTURES", symbol="CRUDEOIL",
        instrument_type="FUTCOM", direction="LONG",
        opportunity_action="BUY FUTURES", risk_status="APPROVED",
        quality_score=70,
    )

    all_rows = await opportunity_ledger.list_opportunities(days=90, limit=20)
    assert all_rows["count"] == 2
    assert {row["risk_status"] for row in all_rows["opportunities"]} == {"DENIED", "APPROVED"}

    mcx_rows = await opportunity_ledger.list_opportunities(
        days=90, exchange="MCX", risk_status="APPROVED", limit=20
    )
    assert mcx_rows["count"] == 1
    assert mcx_rows["opportunities"][0]["symbol"] == "CRUDEOIL"
    assert "not orders" in mcx_rows["note"]


@pytest.mark.asyncio
async def test_all_index_opportunity_scope_excludes_stock_and_mcx(opportunity_session):
    common = dict(instrument_type="OPTIONS", direction="BULLISH", opportunity_action="BUY CE", quality_score=70)
    for key, symbol, exchange, segment in (
        ("idx:nifty", "NIFTY", "NSE", "INDEX_OPTIONS"),
        ("idx:bank", "BANKNIFTY", "NSE", "INDEX_OPTIONS"),
        ("idx:fin", "FINNIFTY", "NSE", "INDEX_OPTIONS"),
        ("idx:sensex", "SENSEX", "BSE", "INDEX_OPTIONS"),
        ("stock:reliance", "RELIANCE", "NSE", "STOCK_OPTIONS"),
        ("mcx:crude", "CRUDEOIL", "MCX", "COMMODITY_FUTURES"),
    ):
        await opportunity_ledger.record_opportunity(
            event_key=key, exchange=exchange, segment=segment, symbol=symbol, **common
        )
    result = await opportunity_ledger.list_opportunities(days=90, index_only=True, limit=20)
    assert {row["symbol"] for row in result["opportunities"]} == {"NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"}
    assert result["count"] == 4
