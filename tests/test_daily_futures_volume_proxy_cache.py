import asyncio
import time
from types import SimpleNamespace

import pytest

from app.services.data_fetcher import DataFetcher


def _install_daily_proxy_fakes(monkeypatch, candles):
    import app.services.angel_one as angel_one_module

    calls = []

    async def fake_get_futures_candle_data(
        symbol, interval, from_date, to_date
    ):
        calls.append((symbol, interval, from_date, to_date))
        await asyncio.sleep(0)
        return candles

    fake_session = SimpleNamespace(
        is_configured=True,
        get_futures_candle_data=fake_get_futures_candle_data,
    )
    monkeypatch.setattr(angel_one_module, "angel_session", fake_session)
    from app.services import data_fetcher as data_fetcher_module
    monkeypatch.setattr(data_fetcher_module, "is_market_hours_ist", lambda: True)

    async def fake_base(self, symbol, days):
        return {
            "closes": [100.0, 101.0],
            "volumes": [0, 0],
            "data_source": "test",
        }

    monkeypatch.setattr(DataFetcher, "_get_historical_prices_base", fake_base)
    monkeypatch.setattr(DataFetcher, "_DAILY_FUTURES_VOLUME_PROXY_CACHE", {})
    monkeypatch.setattr(DataFetcher, "_DAILY_FUTURES_VOLUME_PROXY_TASKS", {})
    return angel_one_module, calls


@pytest.mark.asyncio
async def test_daily_futures_volume_enrichment_single_flights_across_instances(
    monkeypatch,
):
    candles = [
        {"close": 100.0, "volume": 1200},
        {"close": 101.0, "volume": 1400},
    ]
    angel_module, calls = _install_daily_proxy_fakes(monkeypatch, candles)
    token = angel_module.set_angel_call_priority(
        angel_module.ANGEL_PRIORITY_BACKGROUND
    )
    try:
        first_fetcher = DataFetcher()
        second_fetcher = DataFetcher()
        first, second = await asyncio.gather(
            first_fetcher.get_historical_prices("NIFTY", days=75),
            second_fetcher.get_historical_prices("NIFTY", days=75),
        )
    finally:
        angel_module.reset_angel_call_priority(token)

    assert len(calls) == 1
    assert first["volumes"] == [1200, 1400]
    assert second["volumes"] == [1200, 1400]
    assert DataFetcher._DAILY_FUTURES_VOLUME_PROXY_TASKS == {}


@pytest.mark.asyncio
async def test_daily_futures_volume_success_cache_returns_independent_copies(
    monkeypatch,
):
    candles = [
        {"close": 100.0, "volume": 1200},
        {"close": 101.0, "volume": 1400},
    ]
    angel_module, calls = _install_daily_proxy_fakes(monkeypatch, candles)
    token = angel_module.set_angel_call_priority(
        angel_module.ANGEL_PRIORITY_BACKGROUND
    )
    try:
        first = await DataFetcher().get_historical_prices("BANKNIFTY", days=75)
        first["volumes"][0] = 999999
        second = await DataFetcher().get_historical_prices("BANKNIFTY", days=75)
    finally:
        angel_module.reset_angel_call_priority(token)

    assert len(calls) == 1
    assert second["volumes"] == [1200, 1400]
    cache_key = ("BANKNIFTY", 75, 2, calls[0][3][:10])
    expires_at, cached_value = DataFetcher._DAILY_FUTURES_VOLUME_PROXY_CACHE[
        cache_key
    ]
    assert time.monotonic() < expires_at <= time.monotonic() + 300.0
    assert cached_value == (1200, 1400)


@pytest.mark.asyncio
async def test_daily_futures_volume_failure_is_short_cached_then_retried(
    monkeypatch,
):
    angel_module, calls = _install_daily_proxy_fakes(monkeypatch, [])
    token = angel_module.set_angel_call_priority(
        angel_module.ANGEL_PRIORITY_BACKGROUND
    )
    try:
        first = await DataFetcher().get_historical_prices("FINNIFTY", days=75)
        second = await DataFetcher().get_historical_prices("FINNIFTY", days=75)
        assert first["volumes"] == [0, 0]
        assert second["volumes"] == [0, 0]
        assert len(calls) == 1

        cache_key = ("FINNIFTY", 75, 2, calls[0][3][:10])
        DataFetcher._DAILY_FUTURES_VOLUME_PROXY_CACHE[cache_key] = (
            time.monotonic() - 1,
            None,
        )
        await DataFetcher().get_historical_prices("FINNIFTY", days=75)
    finally:
        angel_module.reset_angel_call_priority(token)

    assert len(calls) == 2


@pytest.mark.asyncio
async def test_daily_futures_volume_enrichment_remains_background_only(monkeypatch):
    candles = [
        {"close": 100.0, "volume": 1200},
        {"close": 101.0, "volume": 1400},
    ]
    angel_module, calls = _install_daily_proxy_fakes(monkeypatch, candles)
    token = angel_module.set_angel_call_priority(
        angel_module.ANGEL_PRIORITY_NORMAL
    )
    try:
        result = await DataFetcher().get_historical_prices("SENSEX", days=75)
    finally:
        angel_module.reset_angel_call_priority(token)

    assert result["volumes"] == [0, 0]
    assert calls == []
