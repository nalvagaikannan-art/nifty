"""End-to-end Angel One option-chain mapping tests with mocked broker quotes."""

from types import SimpleNamespace

import pytest

from app.services.angel_one import AngelOneError, AngelOneSession


class _FakeAsyncClient:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


def _chain_session(monkeypatch, fetched):
    session = AngelOneSession()
    session._instruments = [
        {
            "name": "RELIANCE", "exch_seg": "NFO",
            "instrumenttype": "OPTSTK", "expiry": "31DEC2099",
            "symbol": "RELIANCE31DEC20992500CE", "token": "CE-1",
            "strike": "250000", "lotsize": "250", "tick_size": "0.05",
        },
        {
            "name": "RELIANCE", "exch_seg": "NFO",
            "instrumenttype": "OPTSTK", "expiry": "31DEC2099",
            "symbol": "RELIANCE31DEC20992500PE", "token": "PE-1",
            "strike": "250000", "lotsize": "250", "tick_size": "0.05",
        },
    ]

    async def _noop(*args, **kwargs):
        return None

    async def _run_sdk_call(*args, **kwargs):
        return {"status": True, "data": {"fetched": fetched}}

    session.ensure_session = _noop
    session._ensure_instruments = _noop
    session._throttle = _noop
    session._resolve_futures_token = _noop
    session._obj = SimpleNamespace(getMarketData=lambda **kwargs: None)
    session._run_sdk_call = _run_sdk_call
    monkeypatch.setattr("app.services.angel_one.httpx.AsyncClient", _FakeAsyncClient)
    return session


@pytest.mark.asyncio
async def test_option_chain_maps_mocked_ce_and_pe_broker_fields(monkeypatch):
    session = _chain_session(monkeypatch, [
        {
            "symbolToken": "CE-1", "ltp": "125.5", "opnInterest": "12000",
            "opnInterestChange": "150", "tradeVolume": "900",
        },
        {
            "symbolToken": "PE-1", "ltp": "98.25", "opnInterest": "15000",
            "opnInterestChange": "-75", "tradeVolume": "1100",
        },
    ])

    result = await session.get_option_chain(
        "RELIANCE", expiry="31DEC2099", strikes_each_side=0, spot_price=2500,
    )

    assert len(result["data"]) == 1
    row = result["data"][0]
    assert row["CE"]["lastPrice"] == 125.5
    assert row["CE"]["openInterest"] == 12000.0
    assert row["CE"]["changeinOpenInterest"] == 150.0
    assert row["CE"]["totalTradedVolume"] == 900.0
    assert row["PE"]["lastPrice"] == 98.25
    assert row["PE"]["openInterest"] == 15000.0
    assert row["PE"]["changeinOpenInterest"] == -75.0
    assert row["PE"]["totalTradedVolume"] == 1100.0


@pytest.mark.asyncio
async def test_option_chain_keeps_missing_values_none_and_real_zero(monkeypatch):
    session = _chain_session(monkeypatch, [
        {
            "symbolToken": "CE-1", "ltp": None, "opnInterest": "",
            "opnInterestChange": 0, "tradeVolume": "invalid",
        },
        {
            "symbolToken": "PE-1", "ltp": "0", "opnInterest": "0",
            "opnInterestChange": None, "tradeVolume": 0,
        },
    ])

    result = await session.get_option_chain(
        "RELIANCE", expiry="31DEC2099", strikes_each_side=0, spot_price=2500,
    )

    row = result["data"][0]
    assert row["CE"]["lastPrice"] is None
    assert row["CE"]["openInterest"] is None
    assert row["CE"]["changeinOpenInterest"] == 0.0
    assert row["CE"]["totalTradedVolume"] is None
    assert row["PE"]["lastPrice"] == 0.0
    assert row["PE"]["openInterest"] == 0.0
    assert row["PE"]["changeinOpenInterest"] is None
    assert row["PE"]["totalTradedVolume"] == 0.0


@pytest.mark.asyncio
async def test_option_chain_does_not_attach_unmatched_token_to_either_leg(monkeypatch):
    session = _chain_session(monkeypatch, [
        {"symbolToken": "UNRELATED", "ltp": "999", "opnInterest": "999"},
    ])

    with pytest.raises(AngelOneError, match="Quote batch returned no matchable rows"):
        await session.get_option_chain(
            "RELIANCE", expiry="31DEC2099", strikes_each_side=0, spot_price=2500,
        )


@pytest.mark.asyncio
async def test_option_chain_keeps_a_missing_pe_quote_absent(monkeypatch):
    session = _chain_session(monkeypatch, [
        {"symbolToken": "CE-1", "ltp": "125.5", "opnInterest": "12000"},
    ])

    result = await session.get_option_chain(
        "RELIANCE", expiry="31DEC2099", strikes_each_side=0, spot_price=2500,
    )

    row = result["data"][0]
    assert row["CE"]["lastPrice"] == 125.5
    assert "PE" not in row


@pytest.mark.asyncio
async def test_option_chain_rest_fallback_http_429_sets_shared_cooldown(monkeypatch):
    import time

    class _RateLimitedResponse:
        status_code = 429
        content = b'{"message":"Too many requests"}'

        def json(self):
            return {"status": False, "message": "Too many requests"}

    class _RateLimitedClient(_FakeAsyncClient):
        async def post(self, *args, **kwargs):
            return _RateLimitedResponse()

    session = _chain_session(monkeypatch, [])
    session._obj = SimpleNamespace()  # No SDK getMarketData: exercise REST fallback.
    # Keep this test focused on HTTP 429 handling, not fallback auth headers.
    session._quote_headers = lambda: {}
    monkeypatch.setattr(
        "app.services.angel_one.httpx.AsyncClient",
        _RateLimitedClient,
    )

    before = time.time()
    with pytest.raises(AngelOneError, match="HTTP 429"):
        await session.get_option_chain(
            "RELIANCE", expiry="31DEC2099", strikes_each_side=0, spot_price=2500,
        )

    assert session._rate_limit_cooldown_until >= before + 7.5
