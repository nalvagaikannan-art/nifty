from app.utils.expiry import expiry_matches
from datetime import datetime, timedelta, timezone, time
from statistics import median
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select

from app.database import AsyncSessionLocal
from app.models import DailySignalLedger, MarketData, OptionData
from app.services.ledger_performance import (
    _action,
    _grade,
    _grade_premium,
    _premium_return,
    _trade_return,
)
from app.utils.helpers import now_utc_naive
from app.utils.market_session import derivative_session_close_ist

IST = ZoneInfo("Asia/Kolkata")

LATE_CENTER_MINUTES = 14 * 60 + 40
LATE_TOLERANCE_MINUTES = 10
CLOSE_START = time(15, 20)
CLOSE_END = time(15, 30)
EXIT_1540 = time(15, 40)
EXIT_TOLERANCE_MINUTES = 10

INTRADAY_TIME_WINDOWS = (
    ("opening_discovery", "09:15–09:30", time(9, 15), time(9, 30)),
    ("opening_confirmation", "09:30–09:45", time(9, 30), time(9, 45)),
    ("morning_setup", "09:45–10:30", time(9, 45), time(10, 30)),
    ("morning_trend", "10:30–12:00", time(10, 30), time(12, 0)),
    ("midday", "12:00–13:30", time(12, 0), time(13, 30)),
    ("afternoon", "13:30–14:30", time(13, 30), time(14, 30)),
    ("late_session", "14:30–15:00", time(14, 30), time(15, 0)),
    ("closing", "15:00–15:30", time(15, 0), time(15, 30)),
)
NEUTRAL_MOVE_THRESHOLD_PCT = 0.05
NEUTRAL_RANGE_THRESHOLD_PCT = 0.15
MIN_TIME_WINDOW_DAYS = 30


def _to_ist(value) -> Optional[datetime]:
    if value is None:
        return None

    if isinstance(value, str):
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            return None

    if not isinstance(value, datetime):
        return None

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value.astimezone(IST)


def _ledger_event_ist(row: DailySignalLedger) -> Optional[datetime]:
    return _to_ist(row.market_snapshot_timestamp) or _to_ist(row.timestamp)


def _pct(start: float, end: float) -> Optional[float]:
    if start is None or end is None or start <= 0:
        return None
    return (end - start) / start * 100.0


def _nearest_price(
    rows: List[Tuple[datetime, float]],
    target: datetime,
    tolerance_minutes: int = 5,
    allow_future: bool = False,
) -> Optional[float]:
    if not rows:
        return None

    tolerance = timedelta(minutes=tolerance_minutes)
    if allow_future:
        candidates = [
            (abs(ts - target), ts, price)
            for ts, price in rows
            if abs(ts - target) <= tolerance
        ]
        if not candidates:
            return None
        return min(candidates, key=lambda item: (item[0], item[1]))[2]

    candidates = [
        (ts, price)
        for ts, price in rows
        if ts <= target and target - ts <= tolerance
    ]
    if not candidates:
        return None

    # Strict as-of sampling: a later snapshot must never grade an earlier time.
    return max(candidates, key=lambda item: item[0])[1]


def _option_exit_reference_ist(session_date, symbol, expiry):
    """Return the contract-aware option exit reference and hard close.

    Before CAS 2.0 and for an expiring index contract, the reference is
    15:30. Non-expiring index contracts use 15:40, with all quotes capped at
    the contract's 15:45 close. Unknown expiry fails closed via the shared
    market-session helper.
    """
    close_time = derivative_session_close_ist(
        session_date, symbol=symbol, expiry=expiry, derivative_type="index"
    )
    reference_time = min(EXIT_1540, close_time)
    return (
        datetime.combine(session_date, reference_time, tzinfo=IST),
        datetime.combine(session_date, close_time, tzinfo=IST),
    )


def _option_exit_price(series, session_date, symbol, expiry):
    reference, contract_close = _option_exit_reference_ist(
        session_date, symbol, expiry
    )
    # Never grade a post-close quote as an option exit observation.
    eligible = [(ts, price) for ts, price in series if ts <= contract_close]
    price = _nearest_price(
        eligible,
        reference,
        tolerance_minutes=EXIT_TOLERANCE_MINUTES,
        allow_future=True,
    )
    return price, reference, contract_close




def _intraday_window_profile(rows, session_date) -> List[dict]:
    """Classify each sampled session window from as-of spot observations."""
    profiles = []
    for key, label, start_time, end_time in INTRADAY_TIME_WINDOWS:
        start_ts = datetime.combine(session_date, start_time, tzinfo=IST)
        end_ts = datetime.combine(session_date, end_time, tzinfo=IST)
        start_price = _nearest_price(rows, start_ts, tolerance_minutes=5)
        end_price = _nearest_price(rows, end_ts, tolerance_minutes=5)
        observed = [
            price for ts, price in rows
            if start_ts <= ts <= end_ts
        ]

        if start_price is None or end_price is None or len(observed) < 2:
            move_pct = None
            range_pct = None
            state = "NO_DATA"
        else:
            move_pct = _pct(start_price, end_price)
            range_pct = (max(observed) - min(observed)) / start_price * 100
            if (
                abs(move_pct) <= NEUTRAL_MOVE_THRESHOLD_PCT
                and range_pct <= NEUTRAL_RANGE_THRESHOLD_PCT
            ):
                state = "NEUTRAL"
            elif move_pct > NEUTRAL_MOVE_THRESHOLD_PCT:
                state = "UP"
            elif move_pct < -NEUTRAL_MOVE_THRESHOLD_PCT:
                state = "DOWN"
            else:
                state = "CHOPPY"

        profiles.append({
            "key": key,
            "label": label,
            "state": state,
            "move_pct": round(move_pct, 4) if move_pct is not None else None,
            "range_pct": round(range_pct, 4) if range_pct is not None else None,
            "observations": len(observed),
        })
    return profiles


def _aggregate_intraday_windows(daily_profiles: List[dict]) -> List[dict]:
    """Summarize historical window states without presenting them as forecasts."""
    result = []
    for key, label, _start, _end in INTRADAY_TIME_WINDOWS:
        items = [
            (day.get("intraday_windows") or {}).get(key)
            for day in daily_profiles
        ]
        items = [item for item in items if item]
        valid = [item for item in items if item.get("state") != "NO_DATA"]
        moves = [item["move_pct"] for item in valid if item.get("move_pct") is not None]
        ranges = [item["range_pct"] for item in valid if item.get("range_pct") is not None]
        counts = {
            state.lower(): sum(1 for item in valid if item.get("state") == state)
            for state in ("UP", "DOWN", "NEUTRAL", "CHOPPY")
        }
        result.append({
            "key": key,
            "label": label,
            "days": len(items),
            "valid_days": len(valid),
            "coverage_pct": round(len(valid) / len(items) * 100, 1) if items else None,
            "minimum_valid_days": MIN_TIME_WINDOW_DAYS,
            "up_days": counts["up"],
            "down_days": counts["down"],
            "neutral_days": counts["neutral"],
            "choppy_days": counts["choppy"],
            "average_move_pct": round(sum(moves) / len(moves), 4) if moves else None,
            "median_move_pct": round(median(moves), 4) if moves else None,
            "average_range_pct": round(sum(ranges) / len(ranges), 4) if ranges else None,
            "insufficient_data": len(valid) < MIN_TIME_WINDOW_DAYS,
        })
    return result

def _opening_profile(days: List[dict]) -> Dict:
    gaps = []
    boundary_moves = []
    continuation = reversal = neutral = 0

    for day in days:
        gap = day.get("gap_pct")
        boundary = day.get("boundary_move_pct")

        if gap is not None:
            gaps.append(gap)
        if boundary is not None:
            boundary_moves.append(boundary)

        if gap is None or boundary is None:
            neutral += 1
            continue

        if gap == 0 or boundary == 0:
            neutral += 1
        elif gap * boundary > 0:
            continuation += 1
        else:
            reversal += 1

    def summary(values):
        return {
            "count": len(values),
            "average_pct": round(sum(values) / len(values), 4) if values else None,
            "median_pct": round(median(values), 4) if values else None,
        }

    valid_gap_days = sum(
        1 for d in days if d.get("gap_pct") is not None
    )

    return {
        "days": len(days),
        "valid_gap_days": valid_gap_days,
        "coverage_pct": round(
            valid_gap_days / len(days) * 100, 1
        ) if days else None,
        "gap": summary(gaps),
        "open_boundary_09_15_to_09_30": summary(boundary_moves),
        "continuation": continuation,
        "reversal": reversal,
        "neutral_or_missing": neutral,
    }


def _outcome_label(grade: Optional[str]) -> str:
    return {
        "correct": "favourable",
        "wrong": "adverse",
        "flat": "flat",
    }.get(grade, "no_data")


def _aggregate_outcomes(items: List[dict], field: str) -> Dict:
    counts = {
        "favourable": 0,
        "adverse": 0,
        "flat": 0,
        "pending": 0,
        "no_data": 0,
    }
    values = []

    for item in items:
        outcome = item.get(field, "no_data")
        counts[outcome] = counts.get(outcome, 0) + 1

        pct_key = (
            "spot_action_adjusted_return_pct"
            if field == "spot_outcome"
            else "premium_action_adjusted_return_pct"
        )
        value = item.get(pct_key)
        if value is not None:
            values.append(value)

    return {
        **counts,
        "move": {
            "count": len(values),
            "average_pct": round(sum(values) / len(values), 4) if values else None,
            "median_pct": round(median(values), 4) if values else None,
        },
    }


async def compute_session_study(
    symbol: str,
    days: int = 30,
) -> Dict:
    symbol = str(symbol or "").upper().strip()
    if days < 1:
        days = 30

    now_utc = now_utc_naive()
    cutoff = now_utc - timedelta(days=days)
    cutoff_ist = cutoff.replace(tzinfo=timezone.utc).astimezone(IST)

    async with AsyncSessionLocal() as session:
        market_rows = (
            await session.execute(
                select(MarketData)
                .where(MarketData.symbol == symbol)
                .where(MarketData.timestamp >= cutoff - timedelta(days=3))
                .order_by(MarketData.timestamp.asc())
            )
        ).scalars().all()

        ledger_rows = (
            await session.execute(
                select(DailySignalLedger)
                .where(DailySignalLedger.symbol == symbol)
                .where(DailySignalLedger.timestamp >= cutoff)
                .order_by(DailySignalLedger.timestamp.asc())
            )
        ).scalars().all()

        contracts = {
            (
                str(r.expiry or "").strip(),
                round(float(r.strike), 6),
                str(r.option_type or "").upper().strip(),
            )
            for r in ledger_rows
            if r.expiry and r.strike is not None and r.option_type
        }

        option_rows = []
        if contracts:
            filters = [
                and_(
                    expiry_matches(OptionData.expiry, expiry),
                    OptionData.strike == strike,
                    OptionData.option_type == opt,
                )
                for expiry, strike, opt in contracts
            ]

            option_rows = (
                await session.execute(
                    select(OptionData)
                    .where(OptionData.symbol == symbol)
                    .where(
                        OptionData.timestamp >= cutoff - timedelta(days=3)
                    )
                    .where(or_(*filters))
                    .order_by(OptionData.timestamp.asc())
                )
            ).scalars().all()

    market = []
    for row in market_rows:
        ts = _to_ist(row.timestamp)
        try:
            price = float(row.price)
        except (TypeError, ValueError):
            continue
        if ts is None or price <= 0:
            continue
        market.append((ts, price))

    session_map: Dict = {}
    for ts, price in market:
        if not (time(9, 15) <= ts.time() <= time(15, 30)):
            continue
        session_map.setdefault(ts.date(), []).append((ts, price))

    all_trading_dates = sorted(session_map)

    # Warm-up history is retained so the first requested session can still
    # use the immediately preceding trading day's close for gap calculation.
    # Only sessions containing a snapshot at/after the requested IST cutoff
    # belong in the report itself.
    report_dates = [
        session_date
        for session_date in all_trading_dates
        if any(ts >= cutoff_ist for ts, _ in session_map[session_date])
    ]

    daily_profiles = []

    for session_date in report_dates:
        rows = sorted(session_map[session_date], key=lambda x: x[0])

        first_open = _nearest_price(
            rows,
            datetime.combine(session_date, time(9, 15), tzinfo=IST),
            tolerance_minutes=5,
        )

        boundary_0930 = _nearest_price(
            rows,
            datetime.combine(session_date, time(9, 30), tzinfo=IST),
            tolerance_minutes=5,
        )

        close_rows = [
            (ts, price)
            for ts, price in rows
            if CLOSE_START <= ts.time() <= CLOSE_END
        ]

        previous_close = None
        previous_dates = [
            d for d in all_trading_dates
            if d < session_date
        ]
        if previous_dates:
            previous_rows = session_map[previous_dates[-1]]
            if previous_rows:
                previous_close = previous_rows[-1][1]

        gap_pct = _pct(previous_close, first_open)
        boundary_move_pct = _pct(first_open, boundary_0930)

        close_start = close_rows[0][1] if close_rows else None
        close_end = close_rows[-1][1] if close_rows else None

        daily_profiles.append({
            "session_date": session_date.isoformat(),
            "previous_close": previous_close,
            "open_0915": first_open,
            "open_boundary_0930": boundary_0930,
            "gap_pct": gap_pct,
            "boundary_move_pct": boundary_move_pct,
            "close_1520": close_start,
            "close_1530": close_end,
            "closing_window_move_pct": _pct(close_start, close_end),
            "intraday_windows": {
                item["key"]: item
                for item in _intraday_window_profile(rows, session_date)
            },
        })

    option_map: Dict[Tuple[str, float, str], List[Tuple[datetime, float]]] = {}
    for row in option_rows:
        ts = _to_ist(row.timestamp)
        try:
            price = float(row.last_price)
        except (TypeError, ValueError):
            continue
        if ts is None or price <= 0:
            continue
        key = (
            str(row.expiry or "").strip(),
            round(float(row.strike), 6),
            str(row.option_type or "").upper().strip(),
        )
        option_map.setdefault(key, []).append((ts, price))

    for series in option_map.values():
        series.sort(key=lambda x: x[0])

    late_calls = []

    for row in ledger_rows:
        event_ts = _ledger_event_ist(row)
        if event_ts is None:
            continue

        center = event_ts.replace(
            hour=14,
            minute=40,
            second=0,
            microsecond=0,
        )

        if abs(event_ts - center) > timedelta(minutes=LATE_TOLERANCE_MINUTES):
            continue

        date_rows = session_map.get(event_ts.date(), [])
        session_close = next(
            (
                price for ts, price in reversed(date_rows)
                if time(15, 20) <= ts.time() <= time(15, 30)
            ),
            None,
        )

        entry_spot = float(row.spot) if row.spot and row.spot > 0 else None
        entry_premium = None

        for value in (row.entry_price, row.option_ltp_snapshot):
            try:
                if value is not None and float(value) > 0:
                    entry_premium = float(value)
                    break
            except (TypeError, ValueError):
                pass

        item = {
            "id": row.id,
            "session_date": event_ts.date().isoformat(),
            "event_timestamp_ist": event_ts.isoformat(),
            "distance_from_1440_minutes": round(
                abs((event_ts - center).total_seconds()) / 60, 3
            ),
            "action": row.action,
            "option_type": row.option_type,
            "strike": row.strike,
            "expiry": row.expiry,
            "entry_spot": entry_spot,
            "entry_premium": entry_premium,
            "signal_strength": row.signal_strength,
            "lifecycle": row.lifecycle,
            "confirmations": row.confirmations,
            "technical_data_source": row.technical_data_source,
            "spot_outcome": "no_data",
            "option_exit_reference_ist": None,
            "option_contract_close_ist": None,
            "premium_session_exit_outcome": "no_data",
            # Compatibility alias; the reference is now contract-specific.
            "premium_1540_outcome": "no_data",
        }

        if entry_spot and session_close:
            raw = _pct(entry_spot, session_close)
            grade = _grade(_action(row.action), raw)
            item["spot_raw_return_pct"] = round(raw, 4)
            item["spot_action_adjusted_return_pct"] = round(
                _trade_return(row.action, raw), 4
            )
            item["spot_outcome"] = _outcome_label(grade)
        else:
            today_ist = datetime.now(IST).date()
            if event_ts.date() == today_ist and datetime.now(IST).time() < CLOSE_END:
                item["spot_outcome"] = "pending"

        key = (
            str(row.expiry or "").strip(),
            round(float(row.strike), 6),
            str(row.option_type or "").upper().strip(),
        )
        series = option_map.get(key, [])

        exit_price, exit_reference, contract_close = _option_exit_price(
            series, event_ts.date(), row.symbol, row.expiry
        )
        item["option_exit_reference_ist"] = exit_reference.isoformat()
        item["option_contract_close_ist"] = contract_close.isoformat()

        if entry_premium and exit_price:
            raw = _pct(entry_premium, exit_price)
            adjusted = _premium_return(row.action, raw)
            item["premium_session_exit_raw_return_pct"] = round(raw, 4)
            # Preserve the existing premium return field consumed by clients.
            item["premium_action_adjusted_return_pct"] = round(adjusted, 4)
            outcome = _outcome_label(_grade_premium(adjusted))
            item["premium_session_exit_outcome"] = outcome
            item["premium_1540_outcome"] = outcome
        else:
            now_ist = datetime.now(IST)
            window_end = min(
                exit_reference + timedelta(minutes=EXIT_TOLERANCE_MINUTES),
                contract_close,
            )
            if event_ts.date() == now_ist.date() and now_ist < window_end:
                item["premium_session_exit_outcome"] = "pending"
                item["premium_1540_outcome"] = "pending"

        late_calls.append(item)

    market_days = len(daily_profiles)
    closing_valid = sum(
        1 for d in daily_profiles
        if d.get("closing_window_move_pct") is not None
    )

    return {
        "symbol": symbol,
        "days": days,
        "basis": (
            "Read-only Session Study using MarketData + DailySignalLedger "
            "+ selected OptionData; IST session-date normalized; "
            "no strategy score/gate/lifecycle mutation; "
            "no future snapshot is used."
        ),
        "method": {
            "session": "09:15-15:30 IST",
            "opening_gap": "previous trading-day close -> nearest 09:15 snapshot",
            "opening_boundary": "09:15 -> nearest 09:30 snapshot",
            "intraday_windows": "08 IST windows; strict as-of spot snapshots within 5 minutes; UP/DOWN/NEUTRAL/CHOPPY are realized historical movement labels, not forecasts",
            "neutral_thresholds": {
                "absolute_move_pct_max": NEUTRAL_MOVE_THRESHOLD_PCT,
                "intrawindow_range_pct_max": NEUTRAL_RANGE_THRESHOLD_PCT,
            },
            "late_session_center": "14:40 IST",
            "late_session_tolerance_minutes": LATE_TOLERANCE_MINUTES,
            "session_close_window": "15:20-15:30 IST",
            "option_exit_window": (
                "Contract-specific: 15:30 IST for pre-CAS2 or expiring index "
                "contracts; 15:40 IST for non-expiring index contracts; "
                "quotes are capped at each contract's official close"
            ),
        },
        "daily_profiles": daily_profiles,
        "market_days": market_days,
        "opening_profile": _opening_profile(daily_profiles),
        "intraday_time_windows": _aggregate_intraday_windows(daily_profiles),
        "closing_window": {
            "valid_days": closing_valid,
            "coverage_pct": round(
                closing_valid / market_days * 100, 1
            ) if market_days else None,
            "move_average_pct": round(
                sum(
                    d["closing_window_move_pct"]
                    for d in daily_profiles
                    if d.get("closing_window_move_pct") is not None
                ) / closing_valid,
                4,
            ) if closing_valid else None,
            "move_median_pct": round(
                median([
                    d["closing_window_move_pct"]
                    for d in daily_profiles
                    if d.get("closing_window_move_pct") is not None
                ]),
                4,
            ) if closing_valid else None,
        },
        "late_session": {
            "actionable_call_count": len(late_calls),
            "days_with_actionable_call": len({
                x["session_date"] for x in late_calls
            }),
            "spot_session_close": _aggregate_outcomes(
                late_calls, "spot_outcome"
            ),
            "option_session_exit": _aggregate_outcomes(
                late_calls, "premium_session_exit_outcome"
            ),
            # Backward-compatible summary key for existing dashboard clients.
            "option_1540": _aggregate_outcomes(
                late_calls, "premium_1540_outcome"
            ),
            "calls": late_calls,
        },
    }
