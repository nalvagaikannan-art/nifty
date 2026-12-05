from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from app.services.session_study import (
    _option_exit_price,
    _option_exit_reference_ist,
)


IST = ZoneInfo("Asia/Kolkata")


def test_pre_cas2_option_exit_reference_remains_1530():
    reference, close = _option_exit_reference_ist(
        date(2026, 12, 4), "NIFTY", "11DEC2026"
    )
    assert reference.time() == time(15, 30)
    assert close.time() == time(15, 30)


def test_cas2_expiry_contract_option_exit_uses_1530_and_caps_quotes():
    session_date = date(2026, 12, 7)
    reference, close = _option_exit_reference_ist(
        session_date, "NIFTY", "07DEC2026"
    )
    assert reference.time() == time(15, 30)
    assert close.time() == time(15, 30)

    series = [
        (datetime(2026, 12, 7, 15, 30, tzinfo=IST), 102.0),
        (datetime(2026, 12, 7, 15, 31, tzinfo=IST), 999.0),
    ]
    price, used_reference, used_close = _option_exit_price(
        series, session_date, "NIFTY", "07DEC2026"
    )
    assert price == 102.0
    assert used_reference == reference
    assert used_close == close


def test_cas2_non_expiry_option_exit_uses_1540_but_never_post_close_quote():
    session_date = date(2026, 12, 7)
    reference, close = _option_exit_reference_ist(
        session_date, "BANKNIFTY", "10DEC2026"
    )
    assert reference.time() == time(15, 40)
    assert close.time() == time(15, 45)

    series = [
        (datetime(2026, 12, 7, 15, 44, tzinfo=IST), 210.0),
        (datetime(2026, 12, 7, 15, 46, tzinfo=IST), 999.0),
    ]
    price, used_reference, used_close = _option_exit_price(
        series, session_date, "BANKNIFTY", "10DEC2026"
    )
    assert price == 210.0
    assert used_reference == reference
    assert used_close == close


def test_unknown_expiry_fails_closed_to_1530_option_exit():
    reference, close = _option_exit_reference_ist(
        date(2026, 12, 7), "NIFTY", "unknown"
    )
    assert reference.time() == time(15, 30)
    assert close.time() == time(15, 30)
