"""NSE CAS 2.0-aware session boundaries for equity derivatives.

Cash-market CTS remains 09:15-15:30 IST. These helpers only govern
contract-specific equity-derivative observation windows.
"""
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from app.utils.expiry import _parse_expiry_date

IST = ZoneInfo("Asia/Kolkata")
NSE_CAS2_EFFECTIVE_DATE = date(2026, 12, 7)
INDEX_DERIVATIVE_SYMBOLS = frozenset({"NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX"})
CASH_SESSION_CLOSE = time(15, 30)
DERIVATIVE_SESSION_CLOSE = time(15, 45)


def derivative_session_close_ist(
    session_date,
    *,
    symbol,
    expiry=None,
    derivative_type="index",
):
    """Return the official IST close for a derivative contract/session.

    Before CAS 2.0, preserve the 15:30 close. From its effective date,
    stock derivatives close at 15:45 on all days. Index derivatives close
    at 15:30 only when that exact contract expires on the session date;
    other index contracts close at 15:45. Unknown index expiry fails closed
    to 15:30 rather than assuming the extended session.
    """
    if isinstance(session_date, datetime):
        session_date = session_date.astimezone(IST).date() if session_date.tzinfo else session_date.date()
    if not isinstance(session_date, date):
        raise TypeError("session_date must be a date or datetime")

    if session_date < NSE_CAS2_EFFECTIVE_DATE:
        return CASH_SESSION_CLOSE

    kind = str(derivative_type or "index").strip().lower()
    if kind in {"stock", "stock_derivative"}:
        return DERIVATIVE_SESSION_CLOSE

    normalized_symbol = str(symbol or "").strip().upper()
    if normalized_symbol not in INDEX_DERIVATIVE_SYMBOLS:
        return CASH_SESSION_CLOSE

    expiry_date = _parse_expiry_date(expiry)
    if expiry_date is None or expiry_date <= session_date:
        return CASH_SESSION_CLOSE
    return DERIVATIVE_SESSION_CLOSE


def derivative_chain_close_ist(session_date):
    """Mixed-expiry index option chains remain active through 15:45.

    On an index expiry day, only the expiring contract stops at 15:30;
    later-expiry contracts continue to the normal 15:45 derivatives close.
    """
    if isinstance(session_date, datetime):
        session_date = session_date.astimezone(IST).date() if session_date.tzinfo else session_date.date()
    return (
        DERIVATIVE_SESSION_CLOSE
        if isinstance(session_date, date) and session_date >= NSE_CAS2_EFFECTIVE_DATE
        else CASH_SESSION_CLOSE
    )


def cash_session_close_ist():
    """Continuous equity cash trading session close; CAS is a separate phase."""
    return CASH_SESSION_CLOSE
