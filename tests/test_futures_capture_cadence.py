import asyncio
import logging
from datetime import datetime

import pytest

from app.services import futures_candle_store as store


def test_futures_capture_lookback_covers_two_poll_intervals():
    assert store.POLL_INTERVAL_SECONDS == 180
    assert store.FETCH_LOOKBACK_MINUTES == 10
    assert store.FETCH_LOOKBACK_MINUTES * 60 >= 2 * store.POLL_INTERVAL_SECONDS
    assert store.VWAP_MIN_COVERAGE == 0.90


@pytest.mark.parametrize(
    "message",
    [
        "AB1021",
        "AB1021 - Too many requests",
        "Too many requests",
        "historical API rate limit exceeded",
    ],
)
def test_angel_rate_limit_error_recognizes_broker_variants(message):
    assert store._is_angel_rate_limit_error(RuntimeError(message)) is True


@pytest.mark.parametrize(
    "message",
    [
        "Invalid Token",
        "AG8001",
        "network connection reset",
        "unexpected response",
    ],
)
def test_angel_rate_limit_error_does_not_hide_other_failures(message):
    assert store._is_angel_rate_limit_error(RuntimeError(message)) is False


@pytest.mark.asyncio
async def test_collector_logs_ab1021_as_warning_and_keeps_poll_cadence(
    monkeypatch, caplog
):
    now = datetime(2026, 12, 22, 10, 0, tzinfo=store.IST)
    collected = []
    sleep_calls = []

    async def fake_collect(symbol, now=None):
        collected.append(symbol)
        if symbol == "NIFTY":
            raise RuntimeError("AB1021 - Too many requests")
        return {"status": "ok"}

    async def stop_after_one_cycle(seconds):
        sleep_calls.append(seconds)
        raise asyncio.CancelledError

    monkeypatch.setattr(store, "now_ist", lambda: now)
    monkeypatch.setattr(store, "collect_futures_candles_once", fake_collect)
    monkeypatch.setattr(store.asyncio, "sleep", stop_after_one_cycle)
    caplog.set_level(logging.WARNING, logger=store.__name__)

    with pytest.raises(asyncio.CancelledError):
        await store.run_periodic_futures_candle_collection()

    assert collected == list(store.SUPPORTED_INDEX_FUTURES)
    assert sleep_calls == [180]
    assert "AB1021 - Too many requests" in caplog.text
    assert "rate-limited for NIFTY" in caplog.text
    assert "Traceback" not in caplog.text
