"""
Angel One read-only provider validation.
Run only after market close.
Never calls order, position, or placement APIs.
"""
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv("/home/ubuntu/nifty/.env", override=True)

from app.services.angel_one import (
    angel_session,
    AngelOneError,
    AngelOneAuthError,
)


def safe_error_category(exc):
    if isinstance(exc, AngelOneAuthError):
        return "auth_error"
    if angel_session._is_rate_limit_error(exc):
        return "rate_limit_or_access_denied"
    if angel_session._is_invalid_token(exc):
        return "invalid_token"
    if isinstance(exc, AngelOneError):
        return "angel_api_error"
    return type(exc).__name__


SYMBOLS = ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX")
IST = ZoneInfo("Asia/Kolkata")


async def main():
    if not angel_session.is_configured:
        print("CONFIGURATION: FAIL")
        return 1

    print("CONFIGURATION: PASS")
    print("TEST MODE: READ_ONLY")
    print("ORDER/POSITION APIs: NOT USED")

    today = datetime.now(IST)
    start = (today - timedelta(days=5)).strftime("%Y-%m-%d 09:15")
    end = today.strftime("%Y-%m-%d 15:25")

    results = []

    for symbol in SYMBOLS:
        try:
            quote = await angel_session.get_ltp(symbol)
            valid_quote = (
                isinstance(quote, dict)
                and float(quote.get("ltp", 0) or 0) > 0
            )
            print(f"{symbol} LTP: {'PASS' if valid_quote else 'FAIL'}")
            results.append(valid_quote)
        except Exception as exc:
            print(f"{symbol} LTP: FAIL ({safe_error_category(exc)})")
            results.append(False)

        try:
            candles = await angel_session.get_candle_data(
                symbol=symbol,
                interval="FIVE_MINUTE",
                from_date=start,
                to_date=end,
                fail_fast_rate_limit=True,
            )
            valid_candles = isinstance(candles, list) and len(candles) > 0
            print(
                f"{symbol} CANDLES: "
                f"{'PASS' if valid_candles else 'FAIL'}"
                f" (rows={len(candles) if isinstance(candles, list) else 0})"
            )
            results.append(valid_candles)
        except Exception as exc:
            print(f"{symbol} CANDLES: FAIL ({safe_error_category(exc)})")
            results.append(False)

    passed = sum(results)
    print(f"SUMMARY: {passed}/{len(results)} checks passed")
    print("SESSION: process will exit; no explicit broker logout requested")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
