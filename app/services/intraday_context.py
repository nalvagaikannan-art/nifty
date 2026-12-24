"""Deterministic intraday timing and neutral-market context.

This module is read-only. Time windows are descriptive; only opening discovery,
opening confirmation, closing, and closed-market windows block fresh entries.
Neutral detection requires complete indicators so missing data is never called
neutral.
"""
from datetime import datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
WINDOWS = (
    (time(9, 15), time(9, 30), "OPENING_DISCOVERY", "Opening discovery"),
    (time(9, 30), time(9, 45), "OPENING_CONFIRMATION", "Opening confirmation"),
    (time(9, 45), time(10, 30), "MORNING_SETUP", "Morning setup"),
    (time(10, 30), time(12, 0), "MORNING_TREND", "Morning trend"),
    (time(12, 0), time(13, 30), "MIDDAY", "Midday / possible chop"),
    (time(13, 30), time(14, 30), "AFTERNOON", "Afternoon"),
    (time(14, 30), time(15, 0), "LATE_SESSION", "Late session"),
    (time(15, 0), time(15, 30), "CLOSING", "Closing"),
)


def classify_intraday_window(at=None):
    """Return the current NSE intraday window, interpreted in Asia/Kolkata."""
    current = at or datetime.now(IST)
    if current.tzinfo is None:
        current = current.replace(tzinfo=IST)
    else:
        current = current.astimezone(IST)
    clock = current.time()

    if clock < time(9, 15):
        key, label = "PRE_MARKET", "Pre-market"
    elif clock > time(15, 30):
        key, label = "POST_MARKET", "Post-market"
    else:
        key, label = "MIDDAY", "Midday / possible chop"
        for start, end, candidate, candidate_label in WINDOWS:
            if start <= clock < end or (candidate == "CLOSING" and clock == end):
                key, label = candidate, candidate_label
                break

    blocked = key in {
        "PRE_MARKET", "OPENING_DISCOVERY", "OPENING_CONFIRMATION",
        "CLOSING", "POST_MARKET",
    }
    labels_ta = {
        "PRE_MARKET": "சந்தை தொடங்குவதற்கு முன்",
        "OPENING_DISCOVERY": "தொடக்க விலை கண்டறியும் நேரம்",
        "OPENING_CONFIRMATION": "தொடக்க நகர்வு உறுதிப்படுத்தும் நேரம்",
        "MORNING_SETUP": "காலை அமைப்பு உருவாகும் நேரம்",
        "MORNING_TREND": "காலை Trend நேரம்",
        "MIDDAY": "மதிய / பக்கவாட்டு நகர்வு இருக்கக்கூடிய நேரம்",
        "AFTERNOON": "பிற்பகல் நேரம்",
        "LATE_SESSION": "சந்தை முடிவதற்கு முந்தைய நேரம்",
        "CLOSING": "சந்தை முடியும் நேரம்",
        "POST_MARKET": "சந்தை முடிந்த நேரம்",
    }
    return {
        "key": key,
        "label": label,
        "label_ta": labels_ta[key],
        "fresh_entry_time_blocked": blocked,
        "fresh_entry_time_reason": (
            "Fresh entries are blocked during opening discovery/confirmation and closing."
            if key in {"OPENING_DISCOVERY", "OPENING_CONFIRMATION", "CLOSING"}
            else "Market session is closed."
            if key in {"PRE_MARKET", "POST_MARKET"}
            else ""
        ),
    }


def assess_neutral_market(technicals, spot):
    """Detect a compressed/indecisive tape; missing inputs remain UNKNOWN."""
    technicals = technicals or {}
    try:
        adx = float(technicals["adx"])
        di_plus = float(technicals["di_plus"])
        di_minus = float(technicals["di_minus"])
        rsi = float(technicals["rsi"])
        ema20 = float(technicals["ema20"])
        ema50 = float(technicals["ema50"])
        spot = float(spot)
    except (KeyError, TypeError, ValueError, OverflowError):
        return {
            "state": "UNKNOWN",
            "is_neutral": False,
            "reason": "Neutral-state inputs are incomplete; no neutral classification was made.",
        }

    values = (adx, di_plus, di_minus, rsi, ema20, ema50, spot)
    if any(value < 0 for value in values) or spot <= 0 or ema20 <= 0 or ema50 <= 0:
        return {
            "state": "UNKNOWN",
            "is_neutral": False,
            "reason": "Neutral-state inputs are invalid; no neutral classification was made.",
        }

    di_total = di_plus + di_minus
    di_gap = abs(di_plus - di_minus)
    ema_gap_pct = abs(ema20 - ema50) / spot * 100
    neutral = (
        adx <= 18
        and 45 <= rsi <= 55
        and di_gap <= max(4.0, di_total * 0.15)
        and ema_gap_pct <= 0.20
    )
    return {
        "state": "NEUTRAL" if neutral else "DIRECTIONAL_OR_TRANSITIONAL",
        "is_neutral": neutral,
        "reason": (
            "Neutral market: weak trend, balanced directional movement, mid-range RSI and converged EMAs."
            if neutral
            else "Neutral conditions are not all present."
        ),
        "adx": adx,
        "di_gap": round(di_gap, 3),
        "rsi": rsi,
        "ema_gap_pct": round(ema_gap_pct, 4),
    }
