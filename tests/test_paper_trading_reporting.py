from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.dialects import sqlite

from app.services import paper_trading


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows

    def scalar(self):
        return self._rows


class _Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.statements = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def execute(self, statement):
        self.statements.append(statement)
        return self.responses.pop(0)


def _sql(statement):
    return str(statement.compile(dialect=sqlite.dialect()))


@pytest.mark.asyncio
async def test_stats_counts_symbol_filtered_open_trades_when_no_closed_trades(monkeypatch):
    session = _Session([_Rows(2), _Rows([])])
    monkeypatch.setattr(paper_trading, "AsyncSessionLocal", lambda: session)

    result = await paper_trading.get_paper_trade_stats(" nifty ")

    assert result["total_trades"] == 0
    assert result["open_trades"] == 2
    assert "paper_trades.symbol" in _sql(session.statements[0])
    assert "paper_trades.symbol" in _sql(session.statements[1])
    assert "NIFTY" in str(session.statements[0].compile(
        dialect=sqlite.dialect()
    ).params.values())


@pytest.mark.asyncio
async def test_stats_applies_symbol_filter_to_open_count_with_closed_trades(monkeypatch):
    closed = SimpleNamespace(
        pnl=100.0, r_multiple=1.0, market_regime="TREND", signal_strength=65
    )
    session = _Session([_Rows(1), _Rows([closed])])
    monkeypatch.setattr(paper_trading, "AsyncSessionLocal", lambda: session)

    result = await paper_trading.get_paper_trade_stats("banknifty")

    assert result["total_trades"] == 1
    assert result["open_trades"] == 1
    assert all("paper_trades.symbol" in _sql(stmt) for stmt in session.statements)


@pytest.mark.asyncio
async def test_daily_pnl_uses_ist_calendar_day_and_optional_symbol(monkeypatch):
    ist = ZoneInfo("Asia/Kolkata")
    monkeypatch.setattr(
        paper_trading,
        "now_ist",
        lambda: datetime(2026, 12, 5, 0, 15, tzinfo=ist),
    )
    session = _Session([_Rows([SimpleNamespace(pnl=125.0), SimpleNamespace(pnl=-25.0)])])
    monkeypatch.setattr(paper_trading, "AsyncSessionLocal", lambda: session)

    pnl = await paper_trading.get_daily_pnl(" nifty ")

    statement = session.statements[0]
    compiled = statement.compile(dialect=sqlite.dialect())
    params = list(compiled.params.values())

    assert pnl == 100.0
    assert "paper_trades.closed_at >=" in str(compiled)
    assert "paper_trades.closed_at <" in str(compiled)
    assert "paper_trades.symbol" in str(compiled)
    assert datetime(2026, 12, 4, 18, 30) in params
    assert datetime(2026, 12, 5, 18, 30) in params
    assert "NIFTY" in params
