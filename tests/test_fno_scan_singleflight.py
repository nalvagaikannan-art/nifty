import asyncio
import time

import pytest

from app.services.angel_one import AngelOneSession


@pytest.mark.asyncio
async def test_concurrent_forced_fno_scans_share_one_broker_fetch(monkeypatch):
    session = AngelOneSession()
    calls = 0

    async def fake_fetch():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.02)
        result = {"available": True, "rows": [{"symbol": "RELIANCE"}], "cache_hit": False}
        session._fno_stock_scan_cache = result
        session._fno_stock_scan_cache_ts = time.monotonic()
        return result

    monkeypatch.setattr(session, "_fetch_fno_stock_market_scan", fake_fetch)

    results = await asyncio.gather(
        *(session.get_fno_stock_market_scan(cache_ttl=0) for _ in range(8))
    )

    assert calls == 1
    assert len(results) == 8
    assert all(result["available"] is True for result in results)
    assert sum(bool(result.get("coalesced")) for result in results) == 7
