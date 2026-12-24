from datetime import datetime
from zoneinfo import ZoneInfo

from app.services.intraday_context import assess_neutral_market, classify_intraday_window

IST = ZoneInfo("Asia/Kolkata")


def _at(hour, minute):
    return datetime(2026, 12, 24, hour, minute, tzinfo=IST)


def test_intraday_windows_cover_full_nse_session():
    assert classify_intraday_window(_at(9, 14))["key"] == "PRE_MARKET"
    assert classify_intraday_window(_at(9, 15))["key"] == "OPENING_DISCOVERY"
    assert classify_intraday_window(_at(9, 30))["key"] == "OPENING_CONFIRMATION"
    assert classify_intraday_window(_at(9, 45))["key"] == "MORNING_SETUP"
    assert classify_intraday_window(_at(10, 30))["key"] == "MORNING_TREND"
    assert classify_intraday_window(_at(12, 0))["key"] == "MIDDAY"
    assert classify_intraday_window(_at(13, 30))["key"] == "AFTERNOON"
    assert classify_intraday_window(_at(14, 30))["key"] == "LATE_SESSION"
    assert classify_intraday_window(_at(15, 0))["key"] == "CLOSING"
    assert classify_intraday_window(_at(15, 30))["key"] == "CLOSING"
    assert classify_intraday_window(_at(15, 31))["key"] == "POST_MARKET"


def test_opening_and_closing_windows_block_fresh_entries():
    for hour, minute in ((9, 20), (9, 40), (15, 10)):
        assert classify_intraday_window(_at(hour, minute))["fresh_entry_time_blocked"] is True
    for hour, minute in ((10, 0), (11, 0), (13, 45), (14, 45)):
        assert classify_intraday_window(_at(hour, minute))["fresh_entry_time_blocked"] is False


def test_naive_datetime_is_interpreted_as_ist():
    assert classify_intraday_window(datetime(2026, 12, 24, 9, 15))["key"] == "OPENING_DISCOVERY"


def test_neutral_requires_all_core_indicators():
    result = assess_neutral_market(
        {"adx": 14, "di_plus": 18, "di_minus": 17, "rsi": 50, "ema20": 25010, "ema50": 25000},
        25000,
    )
    assert result["state"] == "NEUTRAL"
    assert result["is_neutral"] is True


def test_missing_or_invalid_neutral_inputs_remain_unknown():
    assert assess_neutral_market({"adx": 12}, 25000)["state"] == "UNKNOWN"
    assert assess_neutral_market(
        {"adx": -1, "di_plus": 10, "di_minus": 10, "rsi": 50, "ema20": 25000, "ema50": 25000},
        25000,
    )["state"] == "UNKNOWN"


def test_directional_or_transitional_market_is_not_neutral():
    result = assess_neutral_market(
        {"adx": 28, "di_plus": 30, "di_minus": 8, "rsi": 64, "ema20": 25100, "ema50": 24900},
        25000,
    )
    assert result["is_neutral"] is False
    assert result["state"] == "DIRECTIONAL_OR_TRANSITIONAL"


def test_neutral_context_blocks_directional_entry_in_market_regime(monkeypatch):
    from datetime import datetime
    from app.services import market_regime

    class FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 24, 11, 0, tzinfo=tz)

    monkeypatch.setattr(market_regime, "datetime", FakeDateTime)
    monkeypatch.setattr(market_regime, "_expiry_filter", lambda _value: {"days_left": 7})
    result = market_regime.classify_market_regime({
        "spot": {"price": 25000, "prev_close": 25000, "market_open": True},
        "vix": 15,
        "technicals": {
            "adx": 14, "di_plus": 18, "di_minus": 17, "rsi": 50,
            "ema20": 25010, "ema50": 25000,
        },
        "option_chain": {"expiry": "29DEC2026"},
    })
    assert result["neutral_detected"] is True
    assert result["regime"] == "NO_TRADE"
    assert result["option_buying_allowed"] is False
    assert result["option_selling_allowed"] is False
    assert result["directional_entry_allowed"] is False


def test_missing_neutral_inputs_do_not_create_a_neutral_block(monkeypatch):
    from datetime import datetime
    from app.services import market_regime

    class FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 24, 11, 0, tzinfo=tz)

    monkeypatch.setattr(market_regime, "datetime", FakeDateTime)
    monkeypatch.setattr(market_regime, "_expiry_filter", lambda _value: {"days_left": 7})
    result = market_regime.classify_market_regime({
        "spot": {"price": 25000, "prev_close": 25000, "market_open": True},
        "vix": 15,
        "technicals": {"adx": 12},
        "option_chain": {"expiry": "29DEC2026"},
    })
    assert result["neutral_state"] == "UNKNOWN"
    assert result["neutral_detected"] is False
    assert result["no_trade"] is False


def test_market_closed_time_window_blocks_even_if_provider_flag_is_stale(monkeypatch):
    from datetime import datetime
    from app.services import market_regime

    class FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 24, 8, 30, tzinfo=tz)

    monkeypatch.setattr(market_regime, "datetime", FakeDateTime)
    monkeypatch.setattr(market_regime, "_expiry_filter", lambda _value: {"days_left": 7})
    result = market_regime.classify_market_regime({
        "spot": {"price": 25000, "prev_close": 25000, "market_open": True},
        "vix": 15,
        "technicals": {
            "adx": 28, "di_plus": 30, "di_minus": 8, "rsi": 64,
            "ema20": 25100, "ema50": 24900,
        },
        "option_chain": {"expiry": "29DEC2026"},
    })
    assert result["intraday_window"] == "PRE_MARKET"
    assert result["no_trade"] is True
    assert result["hard_no_trade"] is True
    assert result["directional_entry_allowed"] is False
