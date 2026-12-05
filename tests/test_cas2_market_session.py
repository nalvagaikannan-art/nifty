from datetime import datetime, date, time, timezone
from types import SimpleNamespace

from app.services.call_tracker import _session_close_utc
from app.services.forward_paper_outcomes import _cash_close_utc, _session_valid
from app.services.history_collector import _is_option_chain_market_hours_ist
from app.utils.market_session import (
    derivative_session_close_ist,
    derivative_chain_close_ist,
)


def test_cas2_keeps_legacy_close_before_effective_date():
    assert derivative_session_close_ist(
        date(2026, 12, 4), symbol="NIFTY", expiry="11DEC2026"
    ) == time(15, 30)


def test_cas2_non_expiry_index_derivatives_close_at_1545():
    for symbol in ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"):
        assert derivative_session_close_ist(
            date(2026, 12, 7), symbol=symbol, expiry="10DEC2026"
        ) == time(15, 45)


def test_cas2_expiring_index_contract_stops_at_1530():
    assert derivative_session_close_ist(
        date(2026, 12, 7), symbol="NIFTY", expiry="07DEC2026"
    ) == time(15, 30)


def test_cas2_stock_derivatives_close_at_1545_even_on_expiry():
    assert derivative_session_close_ist(
        date(2026, 12, 7), symbol="RELIANCE",
        expiry="07DEC2026", derivative_type="stock",
    ) == time(15, 45)


def test_unknown_index_expiry_fails_closed_to_1530():
    assert derivative_session_close_ist(
        date(2026, 12, 7), symbol="NIFTY", expiry="not-a-date"
    ) == time(15, 30)


def test_call_tracker_uses_contract_specific_close():
    event = datetime(2026, 12, 7, 4, 0)  # 09:30 IST, UTC-naive
    normal = _session_close_utc(event, "NIFTY", "10DEC2026")
    expiry = _session_close_utc(event, "NIFTY", "07DEC2026")
    assert normal == datetime(2026, 12, 7, 10, 15)
    assert expiry == datetime(2026, 12, 7, 10, 0)


def test_forward_and_shadow_shared_session_gate_respects_expiry():
    event = datetime(2026, 12, 7, 9, 55)  # 15:25 IST, UTC-naive
    non_expiry = SimpleNamespace(symbol="BANKNIFTY", expiry="10DEC2026")
    expiry = SimpleNamespace(symbol="BANKNIFTY", expiry="07DEC2026")

    assert _session_valid(event, 10, non_expiry)[0] is True
    assert _session_valid(event, 10, expiry)[0] is False


def test_cash_spot_history_stays_capped_at_1530():
    event = datetime(2026, 12, 7, 4, 0)
    assert _cash_close_utc(event) == datetime(2026, 12, 7, 10, 0)


def test_mixed_expiry_chain_session_can_continue_to_1545():
    now = datetime(2026, 12, 7, 10, 10).replace(tzinfo=timezone.utc)  # 15:40 IST
    assert _is_option_chain_market_hours_ist(now) is True
    assert derivative_chain_close_ist(date(2026, 12, 7)) == time(15, 45)
