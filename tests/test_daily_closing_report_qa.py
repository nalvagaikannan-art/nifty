import pytest
from datetime import datetime
from zoneinfo import ZoneInfo
from sqlalchemy.exc import IntegrityError

from app.services import daily_closing_report as report


IST = ZoneInfo("Asia/Kolkata")


async def _symbol_has_data(_date, _symbol):
    return 1


@pytest.mark.asyncio
async def test_report_skips_when_no_session_data(monkeypatch):
    async def no_data(_date):
        return 0

    monkeypatch.setattr(report, "_has_session_data", no_data)

    result = await report.generate_daily_closing_report(
        datetime(2026, 12, 4, 16, 0, tzinfo=IST)
    )

    assert result["status"] == "no_session_data"


@pytest.mark.asyncio
async def test_report_skips_existing_report(monkeypatch):
    async def has_data(_date):
        return 10

    async def exists(_date):
        return True

    monkeypatch.setattr(report, "_has_session_data", has_data)
    monkeypatch.setattr(report, "_has_symbol_session_data", _symbol_has_data)
    monkeypatch.setattr(report, "_existing_report", exists)

    result = await report.generate_daily_closing_report(
        datetime(2026, 12, 4, 16, 0, tzinfo=IST)
    )

    assert result["status"] == "already_exists"


@pytest.mark.asyncio
async def test_report_creates_observational_payload(monkeypatch):
    from app.services import ledger_performance, session_study, futures_candle_store

    async def no_futures_estimate(symbol, session_date):
        return {
            "status": "unavailable",
            "reason": "fixture_no_candles",
            "vwap_estimate": None,
            "quality": "broker_candle_derived_estimate_not_exchange_trade_vwap",
        }

    async def has_data(_date):
        return 10

    async def exists(_date):
        return False

    async def study(symbol, days):
        return {"symbol": symbol, "daily_profiles": []}

    async def ledger(symbol, days, horizon_minutes):
        return {"symbol": symbol, "records": 3}

    class FakeSession:
        def __init__(self):
            self.added = []
            self.committed = False

        def add(self, item):
            self.added.append(item)

        async def commit(self):
            self.committed = True

    fake_session = FakeSession()

    class FakeSessionContext:
        async def __aenter__(self):
            return fake_session

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(report, "_has_session_data", has_data)
    monkeypatch.setattr(report, "_has_symbol_session_data", lambda _date, _symbol: 1)
    monkeypatch.setattr(report, "_existing_report", exists)
    monkeypatch.setattr(report, "AsyncSessionLocal", FakeSessionContext)

    monkeypatch.setattr(session_study, "compute_session_study", study)
    monkeypatch.setattr(ledger_performance, "compute_ledger_performance", ledger)
    monkeypatch.setattr(futures_candle_store, "get_daily_futures_vwap_estimate", no_futures_estimate)

    result = await report.generate_daily_closing_report(
        datetime(2026, 12, 4, 16, 0, tzinfo=IST)
    )

    assert result["status"] == "created"
    assert fake_session.committed is True
    assert len(fake_session.added) == 1

    saved = fake_session.added[0]
    assert saved.report_date_ist == "2026-12-04"
    assert saved.payload["report_date_ist"] == "2026-12-04"
    assert len(saved.payload["symbols"]) == 4
    assert saved.payload["data_basis"]["execution"] == (
        "read_only_observation; no broker orders"
    )
    assert saved.payload["symbols"]["NIFTY"]["futures_closing_vwap_estimate"]["status"] == "unavailable"
    sessions = saved.payload["market_sessions"]
    assert sessions["equity_cash_cts"] == "09:15-15:30 IST"
    assert sessions["equity_derivatives_normal_session"] == "09:15-15:45 IST"
    assert sessions["index_derivatives_expiry_day_exception"] == "09:15-15:30 IST"
    assert sessions["index_expiry_settlement_underlying_vwap"].startswith("15:00-15:30 IST")
    assert sessions["futures_cas_reference_price_vwap"].startswith("15:15-15:30 IST")
    assert sessions["vwap_windows_are_distinct"] is True
    assert "not index option contracts" in sessions["cas_applies_to"]
    assert "unavailable for expiring index" in saved.payload["data_basis"]["futures_closing_vwap"]


@pytest.mark.asyncio
async def test_report_preserves_partial_symbol_failures(monkeypatch):
    from app.services import ledger_performance, session_study, futures_candle_store

    async def no_futures_estimate(symbol, session_date):
        return {
            "status": "unavailable",
            "reason": "fixture_no_candles",
            "vwap_estimate": None,
            "quality": "broker_candle_derived_estimate_not_exchange_trade_vwap",
        }

    async def has_data(_date):
        return 1

    async def exists(_date):
        return False

    async def study(symbol, days):
        if symbol == "NIFTY":
            raise RuntimeError("fixture study failure")
        return {"daily_profiles": []}

    async def ledger(symbol, days, horizon_minutes):
        return {"records": 1}

    class FakeSession:
        def __init__(self):
            self.added = []

        def add(self, item):
            self.added.append(item)

        async def commit(self):
            pass

    fake_session = FakeSession()

    class FakeSessionContext:
        async def __aenter__(self):
            return fake_session

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(report, "_has_session_data", has_data)
    monkeypatch.setattr(report, "_has_symbol_session_data", lambda _date, _symbol: 1)
    monkeypatch.setattr(report, "_existing_report", exists)
    monkeypatch.setattr(report, "AsyncSessionLocal", FakeSessionContext)
    monkeypatch.setattr(session_study, "compute_session_study", study)
    monkeypatch.setattr(ledger_performance, "compute_ledger_performance", ledger)
    monkeypatch.setattr(futures_candle_store, "get_daily_futures_vwap_estimate", no_futures_estimate)

    result = await report.generate_daily_closing_report(
        datetime(2026, 12, 4, 16, 0, tzinfo=IST)
    )

    assert result["status"] == "created"
    payload = fake_session.added[0].payload
    assert payload["symbols"]["NIFTY"]["status"] == "partial"
    assert "session_study_error" in payload["symbols"]["NIFTY"]
    assert payload["symbols"]["BANKNIFTY"]["status"] == "ok"


@pytest.mark.asyncio
async def test_report_waits_until_option_exit_window_is_complete(monkeypatch):
    called = False

    async def has_data(_date):
        nonlocal called
        called = True
        return 10

    monkeypatch.setattr(report, "_has_session_data", has_data)
    monkeypatch.setattr(report, "_has_symbol_session_data", lambda _date, _symbol: 1)

    result = await report.generate_daily_closing_report(
        datetime(2026, 12, 4, 15, 50, tzinfo=IST)
    )

    assert result["status"] == "option_exit_window_pending"
    assert result["required_after_ist"] == "15:50"
    assert called is False

@pytest.mark.asyncio
async def test_report_handles_concurrent_unique_date_insert(monkeypatch):
    from app.services import ledger_performance, session_study

    async def has_data(_date):
        return 1

    async def exists(_date):
        return False

    async def study(symbol, days):
        return {"daily_profiles": []}

    async def ledger(symbol, days, horizon_minutes):
        return {"records": 1}

    class FakeSession:
        def __init__(self):
            self.added = []
            self.rolled_back = False

        def add(self, item):
            self.added.append(item)

        async def commit(self):
            raise IntegrityError("insert", {}, RuntimeError("unique violation"))

        async def rollback(self):
            self.rolled_back = True

    fake_session = FakeSession()

    class FakeSessionContext:
        async def __aenter__(self):
            return fake_session

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(report, "_has_session_data", has_data)
    monkeypatch.setattr(report, "_has_symbol_session_data", lambda _date, _symbol: 1)
    monkeypatch.setattr(report, "_existing_report", exists)
    monkeypatch.setattr(report, "AsyncSessionLocal", FakeSessionContext)
    monkeypatch.setattr(session_study, "compute_session_study", study)
    monkeypatch.setattr(ledger_performance, "compute_ledger_performance", ledger)

    result = await report.generate_daily_closing_report(
        datetime(2026, 12, 4, 16, 0, tzinfo=IST)
    )

    assert result["status"] == "already_exists"
    assert fake_session.rolled_back is True
    assert len(fake_session.added) == 1



@pytest.mark.asyncio
async def test_report_marks_missing_symbol_data_without_grading_it(monkeypatch):
    from app.services import ledger_performance, session_study

    async def has_data(_date):
        return 1

    async def symbol_data(_date, symbol):
        return 0 if symbol == "SENSEX" else 1

    async def exists(_date):
        return False

    async def study(symbol, days):
        return {"daily_profiles": []}

    async def ledger(symbol, days, horizon_minutes):
        return {"actionable_episodes": 1}

    class FakeSession:
        def __init__(self):
            self.added = []
        def add(self, item):
            self.added.append(item)
        async def commit(self):
            pass

    fake_session = FakeSession()
    class FakeSessionContext:
        async def __aenter__(self):
            return fake_session
        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(report, "_has_session_data", has_data)
    monkeypatch.setattr(report, "_has_symbol_session_data", symbol_data)
    monkeypatch.setattr(report, "_existing_report", exists)
    monkeypatch.setattr(report, "AsyncSessionLocal", FakeSessionContext)
    monkeypatch.setattr(session_study, "compute_session_study", study)
    monkeypatch.setattr(ledger_performance, "compute_ledger_performance", ledger)

    result = await report.generate_daily_closing_report(
        datetime(2026, 12, 4, 16, 0, tzinfo=IST)
    )

    assert result["status"] == "created"
    symbols = fake_session.added[0].payload["symbols"]
    assert symbols["NIFTY"]["status"] == "ok"
    assert symbols["SENSEX"]["status"] == "no_session_data"
    assert symbols["SENSEX"]["data_coverage"]["market_data_rows"] == 0
    assert "ledger_performance" not in symbols["SENSEX"]
    assert symbols["SENSEX"]["futures_closing_vwap_estimate"]["vwap_estimate"] is None


def test_historical_best_call_requires_minimum_matured_net_samples():
    def symbol_item(action, count, *, status="ok", net_grade="correct"):
        return {
            "status": status,
            "data_coverage": {"market_data_rows": 100},
            "ledger_performance": {
                "fresh_entry_performance": {
                    "contract_episode_results": [
                        {
                            "status": "graded",
                            "action": action,
                            "premium_net_grade": net_grade,
                            "premium_net_return_pct": 1.25 if net_grade == "correct" else -1.1,
                        }
                        for _ in range(count)
                    ]
                }
            },
        }

    symbols = {
        "NIFTY": symbol_item("BUY CE", 5),
        "BANKNIFTY": symbol_item("BUY PE", 4),
        "FINNIFTY": symbol_item("BUY CE", 8, status="partial"),
        "SENSEX": {
            "status": "ok",
            "data_coverage": {"market_data_rows": 100},
            "ledger_performance": {
                "fresh_entry_performance": {
                    "contract_episode_results": [
                        {"status": "pending", "action": "BUY PE", "premium_net_grade": "correct", "premium_net_return_pct": 2.0}
                        for _ in range(10)
                    ]
                }
            },
        },
    }

    result = report._historical_best_call(symbols, min_samples=5)
    assert result["status"] == "available"
    assert result["is_live_signal"] is False
    assert result["best"]["symbol"] == "NIFTY"
    assert result["best"]["action"] == "BUY CE"
    assert result["best"]["sample_count"] == 5
    assert len(result["candidates"]) == 1


def test_historical_best_call_fails_closed_when_samples_are_insufficient():
    symbols = {
        "NIFTY": {
            "status": "ok",
            "data_coverage": {"market_data_rows": 1},
            "ledger_performance": {
                "fresh_entry_performance": {
                    "contract_episode_results": [
                        {"status": "graded", "action": "BUY CE", "premium_net_grade": "correct", "premium_net_return_pct": 1.0}
                        for _ in range(4)
                    ]
                }
            },
        }
    }
    result = report._historical_best_call(symbols, min_samples=5)
    assert result["status"] == "insufficient_data"
    assert result["best"] is None
    assert result["candidates"] == []
