from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.models import FuturesCandle
from app.services.futures_candle_store import (
    calculate_broker_candle_vwap_estimate,
    _daily_futures_vwap_window,
    _parse_candle_timestamp,
)


IST = ZoneInfo("Asia/Kolkata")


def _bars(count=30, volume=100, start_time=(15, 15)):
    start = datetime(2026, 12, 7, start_time[0], start_time[1], tzinfo=IST)
    return [
        {
            "timestamp": start + timedelta(minutes=index),
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": volume,
        }
        for index in range(count)
    ]


def test_futures_vwap_estimate_uses_typical_price_times_volume():
    bars = _bars()
    bars[0].update(high=103.0, low=99.0, close=101.0, volume=200)

    result = calculate_broker_candle_vwap_estimate(bars, date(2026, 12, 7))

    expected = (((103 + 99 + 101) / 3) * 200 + (100 * 100 * 29)) / (200 + 100 * 29)
    assert result["status"] == "available_estimate"
    assert result["vwap_estimate"] == round(expected, 4)
    assert result["observed_bars"] == 30
    assert result["coverage"] == 1.0
    assert result["quality"] == "broker_candle_derived_estimate_not_exchange_trade_vwap"


def test_futures_vwap_estimate_rejects_insufficient_window_coverage():
    result = calculate_broker_candle_vwap_estimate(
        _bars(26), date(2026, 12, 7)
    )

    assert result["status"] == "unavailable"
    assert result["vwap_estimate"] is None
    assert result["observed_bars"] == 26
    assert result["coverage"] < 0.90


def test_futures_vwap_estimate_rejects_zero_total_volume():
    result = calculate_broker_candle_vwap_estimate(
        _bars(30, volume=0), date(2026, 12, 7)
    )

    assert result["status"] == "unavailable"
    assert result["total_volume"] == 0
    assert result["vwap_estimate"] is None


def test_futures_vwap_estimate_ignores_bars_outside_window_and_other_day():
    bars = _bars()
    bars.append({
        "timestamp": datetime(2026, 12, 7, 15, 45, tzinfo=IST),
        "high": 1000,
        "low": 1000,
        "close": 1000,
        "volume": 100000,
    })
    bars.append({
        "timestamp": datetime(2026, 12, 8, 15, 15, tzinfo=IST),
        "high": 1000,
        "low": 1000,
        "close": 1000,
        "volume": 100000,
    })

    result = calculate_broker_candle_vwap_estimate(bars, date(2026, 12, 7))

    assert result["status"] == "available_estimate"
    assert result["observed_bars"] == 30
    assert result["vwap_estimate"] == 100.0


def test_futures_candle_timestamp_normalizes_naive_angel_time_to_utc():
    parsed = _parse_candle_timestamp("2026-12-07 15:15:00")

    assert parsed == datetime(2026, 12, 7, 9, 45)
    assert parsed.tzinfo is None


def test_futures_candle_model_keeps_contract_identity_and_separate_table():
    assert FuturesCandle.__tablename__ == "futures_candles"
    columns = FuturesCandle.__table__.columns
    assert {"underlying", "exchange", "tradingsymbol", "instrument_token",
            "expiry", "interval", "timestamp", "open", "high", "low",
            "close", "volume", "data_source", "fetched_at"} <= set(columns.keys())
    unique_constraints = [
        constraint for constraint in FuturesCandle.__table__.constraints
        if getattr(constraint, "name", None) == "uq_futures_candle_contract_interval_timestamp"
    ]
    assert len(unique_constraints) == 1



def test_futures_vwap_estimate_supports_legacy_and_expiry_1500_to_1530_window():
    bars = _bars(start_time=(15, 0))
    # A post-close candle must not contaminate the 15:00-15:30 estimate.
    bars.append({
        "timestamp": datetime(2026, 12, 7, 15, 30, tzinfo=IST),
        "high": 900.0,
        "low": 900.0,
        "close": 900.0,
        "volume": 100000,
    })

    result = calculate_broker_candle_vwap_estimate(
        bars,
        date(2026, 12, 7),
        window_start=datetime.strptime("15:00", "%H:%M").time(),
        window_end=datetime.strptime("15:30", "%H:%M").time(),
    )

    assert result["status"] == "available_estimate"
    assert result["observed_bars"] == 30
    assert result["vwap_estimate"] == 100.0


def test_daily_futures_vwap_window_preserves_legacy_close():
    assert _daily_futures_vwap_window(
        date(2026, 12, 4), "NIFTY", "10DEC2026"
    ) == (
        datetime.strptime("15:00", "%H:%M").time(),
        datetime.strptime("15:30", "%H:%M").time(),
    )


def test_daily_futures_vwap_window_uses_nse_derivatives_close_for_non_expiry():
    assert _daily_futures_vwap_window(
        date(2026, 12, 7), "NIFTY", "10DEC2026"
    ) == (
        datetime.strptime("15:15", "%H:%M").time(),
        datetime.strptime("15:45", "%H:%M").time(),
    )


def test_expiring_index_futures_do_not_mislabel_reference_window_as_daily_close_vwap():
    assert _daily_futures_vwap_window(
        date(2026, 12, 7), "NIFTY", "07DEC2026"
    ) is None


def test_unknown_index_expiry_fails_closed_for_daily_closing_vwap():
    assert _daily_futures_vwap_window(
        date(2026, 12, 7), "NIFTY", "invalid-expiry"
    ) is None
