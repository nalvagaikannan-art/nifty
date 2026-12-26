"""Fail-closed freshness checks for REST option-chain snapshots.

The fetched_at timestamp is the application's original acquisition time. It
must not be refreshed when a cached chain is served again.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

MAX_OPTION_CHAIN_AGE_SECONDS = 60.0
MAX_FUTURE_SKEW_SECONDS = 5.0


def assess_option_chain_freshness(
    fetched_at: Any,
    *,
    now: datetime | None = None,
    max_age_seconds: float = MAX_OPTION_CHAIN_AGE_SECONDS,
) -> dict:
    """Return freshness metadata; missing/invalid timestamps fail closed."""
    if not isinstance(fetched_at, str) or not fetched_at.strip():
        return {
            "available": False,
            "stale": True,
            "age_seconds": None,
            "max_age_seconds": float(max_age_seconds),
            "reason": "missing_fetched_at",
        }

    value = fetched_at.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        fetched = datetime.fromisoformat(value)
    except (TypeError, ValueError, OverflowError):
        return {
            "available": False,
            "stale": True,
            "age_seconds": None,
            "max_age_seconds": float(max_age_seconds),
            "reason": "invalid_fetched_at",
        }

    # Application-generated timestamps are timezone-aware. For legacy
    # naive ISO values, use UTC consistently rather than local host time.
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=timezone.utc)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    age = (current.astimezone(timezone.utc) - fetched.astimezone(timezone.utc)).total_seconds()
    if age < -MAX_FUTURE_SKEW_SECONDS:
        return {
            "available": False,
            "stale": True,
            "age_seconds": round(age, 3),
            "max_age_seconds": float(max_age_seconds),
            "reason": "fetched_at_in_future",
        }

    age = max(0.0, age)
    stale = age > float(max_age_seconds)
    return {
        "available": not stale,
        "stale": stale,
        "age_seconds": round(age, 3),
        "max_age_seconds": float(max_age_seconds),
        "reason": "option_chain_stale" if stale else None,
    }
