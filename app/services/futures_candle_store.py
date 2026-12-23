"""Contract-scoped persistence and explicitly approximate futures VWAP analytics.

Broker 1-minute OHLCV bars are not exchange tick/trade data. Any VWAP
computed here is therefore labelled a broker-candle-derived estimate.
"""
import asyncio
import logging
import math
from datetime import datetime, timedelta, timezone, time as clock_time
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import FuturesCandle
from app.services.angel_one import (
    ANGEL_PRIORITY_BACKGROUND,
    angel_session,
    reset_angel_call_priority,
    set_angel_call_priority,
)
from app.utils.helpers import NSE_HOLIDAYS, now_ist
from app.utils.market_session import (
    NSE_CAS2_EFFECTIVE_DATE,
    derivative_session_close_ist,
)

logger = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
SUPPORTED_INDEX_FUTURES = ("NIFTY", "BANKNIFTY", "FINNIFTY", "SENSEX")
POLL_INTERVAL_SECONDS = 180
FETCH_LOOKBACK_MINUTES = 10
VWAP_START = clock_time(15, 15)
VWAP_END = clock_time(15, 45)
VWAP_EXPECTED_BARS = 30
VWAP_MIN_COVERAGE = 0.90


def _is_angel_rate_limit_error(exc):
    """Recognize Angel One's documented rate-limit response variants."""
    message = str(exc).casefold()
    return any(
        marker in message
        for marker in ("ab1021", "too many requests", "rate limit")
    )


def _daily_futures_vwap_window(session_date, symbol, expiry):
    """Return the supported daily-close VWAP window, or None if unverified.

    Before CAS 2.0 the futures session ended at 15:30, so its final
    half-hour was 15:00-15:30. From CAS 2.0, NSE specifies 15:15-15:45
    for derivatives daily closing-price VWAP. Expiring index contracts
    cease trading at 15:30, so do not substitute the distinct 15:00-15:30
    futures reference-price or underlying-index settlement windows.
    """
    if session_date < NSE_CAS2_EFFECTIVE_DATE:
        return clock_time(15, 0), clock_time(15, 30)
    close_time = derivative_session_close_ist(
        session_date, symbol=symbol, expiry=expiry
    )
    if close_time <= clock_time(15, 30):
        return None
    return VWAP_START, VWAP_END


def _parse_candle_timestamp(value):
    """Normalize broker timestamps to UTC-naive database convention."""
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = str(value or "").strip()
        if not raw:
            return None
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
                try:
                    parsed = datetime.strptime(raw, fmt)
                    break
                except ValueError:
                    continue
            else:
                return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=IST)
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


def calculate_broker_candle_vwap_estimate(
    candles, session_date, *, window_start=VWAP_START, window_end=VWAP_END,
):
    """Typical-price x volume estimate; reject incomplete session windows."""
    by_timestamp = {}
    for candle in candles or []:
        ts = candle.get("timestamp")
        if not isinstance(ts, datetime):
            ts = _parse_candle_timestamp(ts)
        elif ts.tzinfo is not None:
            ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
        if ts is None:
            continue
        local = ts.replace(tzinfo=timezone.utc).astimezone(IST)
        if local.date() != session_date or not (window_start <= local.time() < window_end):
            continue
        try:
            high = float(candle["high"])
            low = float(candle["low"])
            close = float(candle["close"])
            volume = int(candle["volume"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if volume < 0 or min(high, low, close) <= 0 or high < low:
            continue
        by_timestamp[ts] = (high + low + close) / 3.0, volume

    observed = len(by_timestamp)
    coverage = observed / VWAP_EXPECTED_BARS
    total_volume = sum(volume for _, volume in by_timestamp.values())
    if coverage < VWAP_MIN_COVERAGE or total_volume <= 0:
        return {
            "status": "unavailable",
            "reason": "insufficient_one_minute_candle_coverage_or_volume",
            "observed_bars": observed,
            "expected_bars": VWAP_EXPECTED_BARS,
            "coverage": round(coverage, 4),
            "total_volume": total_volume,
            "vwap_estimate": None,
            "method": "typical_price_times_volume_over_volume",
            "data_basis": "angel_one_one_minute_historical_ohlcv",
            "quality": "broker_candle_derived_estimate_not_exchange_trade_vwap",
        }

    weighted_value = sum(price * volume for price, volume in by_timestamp.values())
    return {
        "status": "available_estimate",
        "reason": None,
        "observed_bars": observed,
        "expected_bars": VWAP_EXPECTED_BARS,
        "coverage": round(coverage, 4),
        "total_volume": total_volume,
        "vwap_estimate": round(weighted_value / total_volume, 4),
        "method": "typical_price_times_volume_over_volume",
        "data_basis": "angel_one_one_minute_historical_ohlcv",
        "quality": "broker_candle_derived_estimate_not_exchange_trade_vwap",
    }


async def _persist_futures_candles(symbol, contract, candles, fetched_at):
    """Validate bars, read existing contract rows once, then persist once."""
    valid_by_timestamp = {}

    for candle in candles or []:
        timestamp = _parse_candle_timestamp(
            candle.get("timestamp") or candle.get("date")
        )
        if timestamp is None:
            continue
        try:
            open_price = float(candle["open"])
            high = float(candle["high"])
            low = float(candle["low"])
            close = float(candle["close"])
            volume = int(candle.get("volume", 0))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue

        if (
            not all(math.isfinite(value) for value in (
                open_price, high, low, close
            ))
            or min(open_price, high, low, close) <= 0
            or high < max(open_price, low, close)
            or low > min(open_price, high, close)
            or volume < 0
        ):
            continue

        # If the provider repeats a minute, retain its latest payload.
        valid_by_timestamp[timestamp] = {
            "open_price": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
        }

    if not valid_by_timestamp:
        return 0, 0

    exchange = str(contract["exchange"])
    token = str(contract["token"])
    tradingsymbol = str(contract["tradingsymbol"])
    expiry = str(contract["expiry"])
    timestamps = list(valid_by_timestamp)

    inserted = 0
    updated = 0

    async with AsyncSessionLocal() as session:
        existing_result = await session.scalars(
            select(FuturesCandle).where(
                FuturesCandle.exchange == exchange,
                FuturesCandle.instrument_token == token,
                FuturesCandle.interval == "ONE_MINUTE",
                FuturesCandle.timestamp.in_(timestamps),
            )
        )
        existing_by_timestamp = {
            row.timestamp: row for row in existing_result.all()
        }

        # No SELECT occurs after the first mutation, avoiding loop autoflush.
        for timestamp, values in valid_by_timestamp.items():
            existing = existing_by_timestamp.get(timestamp)
            if existing is not None:
                existing.underlying = symbol
                existing.tradingsymbol = tradingsymbol
                existing.expiry = expiry
                existing.open_price = values["open_price"]
                existing.high = values["high"]
                existing.low = values["low"]
                existing.close = values["close"]
                existing.volume = values["volume"]
                existing.fetched_at = fetched_at
                updated += 1
                continue

            session.add(FuturesCandle(
                underlying=symbol,
                exchange=exchange,
                tradingsymbol=tradingsymbol,
                instrument_token=token,
                expiry=expiry,
                interval="ONE_MINUTE",
                timestamp=timestamp,
                open_price=values["open_price"],
                high=values["high"],
                low=values["low"],
                close=values["close"],
                volume=values["volume"],
                data_source="angel_one_historical_candle",
                fetched_at=fetched_at,
            ))
            inserted += 1

        if inserted or updated:
            await session.commit()

    return inserted, updated


async def collect_futures_candles_once(symbol, now=None):
    """Fetch a short overlap and persist bars without mixing rolled contracts."""
    now = now or now_ist()
    if now.tzinfo is None:
        now = now.replace(tzinfo=IST)
    now = now.astimezone(IST)
    if symbol not in SUPPORTED_INDEX_FUTURES:
        return {"status": "unsupported_symbol", "symbol": symbol}
    if now.weekday() >= 5 or now.date() in NSE_HOLIDAYS.get(now.year, set()):
        return {"status": "market_closed", "symbol": symbol}
    if not (clock_time(9, 15) <= now.time() <= clock_time(15, 46)):
        return {"status": "outside_derivatives_session", "symbol": symbol}
    if not angel_session.is_configured:
        return {"status": "angel_one_not_configured", "symbol": symbol}

    start = now - timedelta(minutes=FETCH_LOOKBACK_MINUTES)
    priority = set_angel_call_priority(ANGEL_PRIORITY_BACKGROUND)
    try:
        contract_info = await angel_session.get_futures_contract_info(symbol)
        if not contract_info:
            return {"status": "futures_contract_unavailable", "symbol": symbol}
        contract_close = derivative_session_close_ist(
            now.date(), symbol=symbol, expiry=contract_info.get("expiry")
        )
        if now.time() > contract_close:
            return {
                "status": "contract_session_closed",
                "symbol": symbol,
                "contract": contract_info.get("tradingsymbol"),
                "expiry": contract_info.get("expiry"),
                "close_ist": contract_close.isoformat(),
            }
        result = await angel_session.get_futures_candle_snapshot(
            symbol,
            interval="ONE_MINUTE",
            from_date=start.strftime("%Y-%m-%d %H:%M"),
            to_date=now.strftime("%Y-%m-%d %H:%M"),
            contract_info=contract_info,
        )
    finally:
        reset_angel_call_priority(priority)

    contract = result.get("contract") or {}
    candles = result.get("candles") or []
    required = ("token", "exchange", "expiry", "tradingsymbol")
    if any(not contract.get(key) for key in required):
        return {"status": "invalid_contract_identity", "symbol": symbol}

    fetched_at = datetime.now(timezone.utc).replace(tzinfo=None)
    inserted, updated = await _persist_futures_candles(
        symbol, contract, candles, fetched_at
    )
    return {
        "status": "ok",
        "symbol": symbol,
        "contract": contract.get("tradingsymbol"),
        "expiry": contract.get("expiry"),
        "received_bars": len(candles),
        "inserted_bars": inserted,
        "updated_bars": updated,
    }


async def run_periodic_futures_candle_collection():
    """Low-priority one-minute futures OHLCV capture for CAS VWAP estimation."""
    logger.info("Futures candle collector started: %s", SUPPORTED_INDEX_FUTURES)
    while True:
        try:
            now = now_ist()
            if now.weekday() < 5 and now.date() not in NSE_HOLIDAYS.get(now.year, set()) and clock_time(9, 15) <= now.time() <= clock_time(15, 46):
                for symbol in SUPPORTED_INDEX_FUTURES:
                    try:
                        result = await collect_futures_candles_once(symbol, now=now)
                        if result.get("status") != "ok":
                            logger.debug("Futures candle capture %s: %s", symbol, result.get("status"))
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        if _is_angel_rate_limit_error(exc):
                            logger.warning(
                                "Futures candle capture rate-limited for %s: %s",
                                symbol,
                                exc,
                            )
                        else:
                            logger.exception(
                                "Futures candle capture failed for %s",
                                symbol,
                            )
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
        except asyncio.CancelledError:
            logger.info("Futures candle collector stopped")
            raise
        except Exception:
            logger.exception("Futures candle collector iteration failed")
            await asyncio.sleep(POLL_INTERVAL_SECONDS)


async def get_daily_futures_vwap_estimate(symbol, session_date):
    """Read one exact session/contract's stored bars and return a quality-gated estimate."""
    # Query the superset needed by both the 15:30 and 15:45 contract closes.
    start_local = datetime.combine(session_date, clock_time(15, 0), tzinfo=IST)
    end_local = datetime.combine(session_date, clock_time(15, 45), tzinfo=IST)
    start_utc = start_local.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = end_local.astimezone(timezone.utc).replace(tzinfo=None)
    async with AsyncSessionLocal() as session:
        rows = (await session.scalars(
            select(FuturesCandle)
            .where(
                FuturesCandle.underlying == symbol,
                FuturesCandle.interval == "ONE_MINUTE",
                FuturesCandle.timestamp >= start_utc,
                FuturesCandle.timestamp < end_utc,
            )
            .order_by(FuturesCandle.timestamp.asc())
        )).all()

    by_contract = {}
    for row in rows:
        key = (row.exchange, row.instrument_token, row.tradingsymbol, row.expiry)
        by_contract.setdefault(key, []).append({
            "timestamp": row.timestamp,
            "high": row.high,
            "low": row.low,
            "close": row.close,
            "volume": row.volume,
        })
    if not by_contract:
        return {
            "status": "unavailable",
            "reason": "no_persisted_futures_candles",
            "vwap_estimate": None,
            "data_basis": "angel_one_one_minute_historical_ohlcv",
            "quality": "broker_candle_derived_estimate_not_exchange_trade_vwap",
        }
    # The instrument master resolver chooses one front-month contract per poll.
    # Never combine records across contract identities; use the contract with
    # the most observations in this requested window.
    identity, candles = max(by_contract.items(), key=lambda item: len(item[1]))
    window = _daily_futures_vwap_window(session_date, symbol, identity[3])
    if window is None:
        return {
            "status": "unavailable",
            "reason": "expiring_index_contract_does_not_cover_daily_closing_vwap_window",
            "vwap_estimate": None,
            "window_start_ist": None,
            "window_end_ist": None,
            "contract": identity[2],
            "expiry": identity[3],
            "exchange": identity[0],
            "instrument_token": identity[1],
            "quality": "broker_candle_derived_estimate_not_exchange_trade_vwap",
            "note": (
                "NSE derivatives daily closing-price VWAP window is 15:15-15:45. "
                "This index contract ceases trading at 15:30; the separate "
                "15:00-15:30 futures reference-price and underlying-index "
                "settlement windows are not substituted."
            ),
        }
    window_start, window_end = window
    estimate = calculate_broker_candle_vwap_estimate(
        candles, session_date, window_start=window_start, window_end=window_end
    )
    estimate.update({
        "window_start_ist": window_start.isoformat(),
        "window_end_ist": window_end.isoformat(),
        "contract": identity[2],
        "expiry": identity[3],
        "exchange": identity[0],
        "instrument_token": identity[1],
    })
    return estimate
